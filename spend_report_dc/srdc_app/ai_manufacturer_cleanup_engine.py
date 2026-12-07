import ast
import os
import re
import time
import traceback
import uuid
from datetime import datetime

import pandas as pd
import requests
from azure.cosmos import CosmosClient
from azure.identity import ClientSecretCredential
from azure.keyvault.secrets import SecretClient
from dotenv import load_dotenv
from spend_report_dc.config import Config
from .library_functions import execute_dbx_query

from .library_functions import (
    df_to_dict,
    get_db_records_as_df,
    notify_ms_teams,
    set_db_records,
    write_tracing_logs,
)

load_dotenv()

_cosmos_ai_jobs_containers = {}

def _ai_job_item_id(request_id, detail_id):
    return f"{request_id}~{str(detail_id)}"

def _get_cosmos_ai_jobs_database_name():
    if DBEnvironment == "PROD":
        return Config.AZURE_COSMOS_DATABASE_PROD
    return Config.AZURE_COSMOS_DATABASE_DEV

def _get_cosmos_connection_settings():
    if DBEnvironment == "PROD":
        endpoint = Config.AZURE_COSMOS_PROD_ENDPOINT or Config.AZURE_COSMOS_ENDPOINT
        key = Config.AZURE_COSMOS_PROD_KEY or Config.AZURE_COSMOS_KEY
    else:
        endpoint = Config.AZURE_COSMOS_ENDPOINT
        key = Config.AZURE_COSMOS_KEY
    return endpoint, key

def _get_cosmos_ai_jobs_container():
    cache_key = DBEnvironment
    if cache_key in _cosmos_ai_jobs_containers:
        return _cosmos_ai_jobs_containers[cache_key]

    endpoint, key = _get_cosmos_connection_settings()
    cosmos_client = CosmosClient(endpoint, credential=key)
    database = cosmos_client.get_database_client(_get_cosmos_ai_jobs_database_name())
    _cosmos_ai_jobs_containers[cache_key] = database.get_container_client(
        Config.AZURE_COSMOS_AI_JOBS_CONTAINER
    )
    return _cosmos_ai_jobs_containers[cache_key]

def get_existing_ai_job_detail_ids(request_id, detail_ids):
    """Return detail IDs that already have a job log in Cosmos (id = request_id~detail_id)."""
    if not detail_ids:
        return set()

    normalized_detail_ids = dedupe_preserve_order(
        [str(detail_id).strip() for detail_id in detail_ids]
    )
    composite_ids = [
        _ai_job_item_id(request_id, detail_id) for detail_id in normalized_detail_ids
    ]
    existing_composite_ids = set()
    container = _get_cosmos_ai_jobs_container()
    chunk_size = 50

    for chunk_start in range(0, len(composite_ids), chunk_size):
        chunk = composite_ids[chunk_start:chunk_start + chunk_size]
        parameters = [
            {"name": f"@id{index}", "value": composite_id}
            for index, composite_id in enumerate(chunk)
        ]
        placeholders = ", ".join(
            f"@id{index}" for index in range(len(chunk))
        )
        query = f"SELECT c.id FROM c WHERE c.id IN ({placeholders})"  # nosec
        for item in container.query_items(
            query=query,
            parameters=parameters,
            enable_cross_partition_query=True,
        ):
            existing_composite_ids.add(str(item["id"]))

    request_prefix = f"{request_id}~"
    return {
        composite_id[len(request_prefix):]
        for composite_id in existing_composite_ids
        if composite_id.startswith(request_prefix)
    }

def filter_detail_ids_for_ai_api(request_id, detail_ids):
    """
    Split detail IDs into those that still need AI processing vs. those already
    logged in Cosmos ai_jobs (from a prior attempt where Python did not finish).
    """
    normalized_detail_ids = dedupe_preserve_order(
        [str(detail_id).strip() for detail_id in detail_ids if str(detail_id).strip()]
    )
    if not normalized_detail_ids:
        return [], []

    try:
        existing_detail_ids = get_existing_ai_job_detail_ids(
            request_id,
            normalized_detail_ids,
        )
    except Exception as e:
        tb = traceback.format_exc()
        notify_ms_teams(
            "ERROR - IMP!",
            {
                "RequestID": request_id,
                "Error": str(e),
                "Traceback": str(tb),
            },
            "404",
            DBEnvironment,
            "Failed while checking Cosmos ai_jobs for existing AI job logs",
            "SRDC",
            "True",
        )
        return normalized_detail_ids, []

    pending_detail_ids = [
        detail_id
        for detail_id in normalized_detail_ids
        if detail_id not in existing_detail_ids
    ]
    skipped_detail_ids = [
        detail_id
        for detail_id in normalized_detail_ids
        if detail_id in existing_detail_ids
    ]
    return pending_detail_ids, skipped_detail_ids

def apply_ai_api_invoice_dtl_status(
    api_response,
    duplicate_detail_ids,
):
    """Update IVCE_LNE_STAT for detail lines sent to or skipped by the AI API call."""
    skipped_detail_ids = api_response.get("SkippedDetailIds") or []
    sent_detail_ids = api_response.get("DetailsIdList") or []

    if api_response["Status"] == "FAILED":
        if duplicate_detail_ids:
            update_api_error_invoice_dtl(duplicate_detail_ids, "AI_API_ERROR_DUPL")
        if sent_detail_ids:
            update_api_error_invoice_dtl(sent_detail_ids, "AI_API_ERROR")
        if skipped_detail_ids:
            update_api_error_invoice_dtl(skipped_detail_ids, "AI")
    else:
        if duplicate_detail_ids:
            update_api_error_invoice_dtl(duplicate_detail_ids, "AI-PENDING-DUPL")
        if sent_detail_ids:
            update_api_error_invoice_dtl(sent_detail_ids, "AI")
        if skipped_detail_ids:
            update_api_error_invoice_dtl(skipped_detail_ids, "AI")

def call_ai_api( detail_ids,new_id):
    response={
        "Response":"",
        "Status":"",
        "DetailsIdList":"",
        "SkippedDetailIds":"",
        "ID":"",
        "StepFailed":""
    }

    pending_detail_ids, skipped_detail_ids = filter_detail_ids_for_ai_api(
        new_id,
        detail_ids,
    )
    response["SkippedDetailIds"] = skipped_detail_ids

    if not pending_detail_ids:
        response["DetailsIdList"] = []
        response["ID"] = new_id
        if skipped_detail_ids:
            response["Status"] = "SUCCESS"
            response["StepFailed"] = "null"
            response["Response"] = (
                "All invoice details already have AI job logs in Cosmos; "
                "skipped AI API call."
            )
        else:
            response["Status"] = "SUCCESS"
            response["StepFailed"] = "null"
            response["Response"] = "No invoice detail IDs to send to AI API."
        return response

    if DBEnvironment == "PROD":
        client_id = Config.AZURE_DATABASE_PROD_CLIENT_ID
        client_secret =  Config.AZURE_DATABASE_PROD_CLIENT_SECRET
        scope= Config.AZURE_DATABASE_PROD_SCOPE
        tenant_id = Config.AZURE_DATABASE_PROD_TENANT_ID
        api_url = Config.AZURE_DATABASE_PROD_API_URL
        token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
    else:
        client_id = Config.AZURE_DATABASE_DEV_CLIENT_ID
        client_secret = Config.AZURE_DATABASE_DEV_CLIENT_SECRET
        scope= Config.AZURE_DATABASE_DEV_SCOPE
        tenant_id = Config.AZURE_DATABASE_DEV_TENANT_ID
        api_url = Config.AZURE_DATABASE_DEV_API_URL
        token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"

    payload = {
        "id": str(new_id),
        "invoice_detail_ids": pending_detail_ids,
        "local_test": False,
        "classify": True
    }

    token_headers = {
        'Content-Type': 'application/x-www-form-urlencoded'
    }
    token_data = {
        'client_id': client_id,
        'client_secret': client_secret,
        'scope': scope,
        'grant_type': 'client_credentials'
    }
    retry_count = 3
    for attempt in range(retry_count):
        token_response = requests.post(token_url, headers=token_headers,
                                       data=token_data, timeout=Config.TIME_OUT_TIME)
        if token_response.status_code != 200 and attempt >= retry_count:
            response={
                        "Response":token_response,
                        "Status": "FAILED",
                        "DetailsIdList": pending_detail_ids,
                        "SkippedDetailIds": skipped_detail_ids,
                        "ID": new_id,
                        "StepFailed": "TokenFailed"
                    }
            notify_ms_teams(
                "ERROR - IMP!",
                response,
                '404',
                DBEnvironment,
                "Failed while trying to get the token for AI API endpoint",
                "SRDC",
                "True"
            )
            return response
        else:
            break

    access_token = token_response.json().get("access_token")

    # Step 2: Call your API with the Bearer token
    api_headers = {
        'Content-Type': 'application/json',
        'Authorization': f"Bearer {access_token}"
    }

    api_response = requests.post(api_url, headers=api_headers,
                                 json=payload, timeout=Config.TIME_OUT_TIME)

    if api_response.status_code != 200:
        response={
                    "Response":api_response,
                    "Status": "FAILED",
                    "DetailsIdList": pending_detail_ids,
                    "SkippedDetailIds": skipped_detail_ids,
                    "ID": new_id,
                    "StepFailed": "API Call Failed"
                }

        notify_ms_teams(
            "ERROR - IMP!",
            response,
            '404',
            DBEnvironment,
            "Failed while calling the AI API endpoint",
            "SRDC",
            "True"
        )
    else:
        response={
                    "Response":api_response,
                    "Status": "SUCCESS",
                    "DetailsIdList": pending_detail_ids,
                    "SkippedDetailIds": skipped_detail_ids,
                    "ID": new_id,
                    "StepFailed": "null"
                }
    return response

def get_description_list_as_dict():
    v_temp_df = pd.read_excel(
        r'Input/Uncleaned_Description_Mapping.xlsx',
        sheet_name='DescriptionList',
        usecols=[0, 1]
    )

    v_temp_df.dropna(inplace=True)

    v_temp_df.iloc[:, 0] = v_temp_df.iloc[:, 0].astype(str)
    v_temp_df['Key_Length'] = v_temp_df.iloc[:, 0].apply(len)
    global gbl_DiscList_df

    gbl_DiscList_df =(
        v_temp_df
        .sort_values(by='Key_Length', ascending=False)
        .drop(columns=['Key_Length'])
    )

def initialize_variable(environment):
    today_date = datetime.now().strftime("%Y-%m-%d")
    log_directory = fr"C:\\SPND_RPT_PRCS_AI\\{environment}\\{today_date}"
    os.makedirs(log_directory, exist_ok=True)



    key_vault_name = "AKS-KV-RPA-PA-"+str(environment).upper()
    key_vault_uri = f"https://{key_vault_name}.vault.azure.net/"


    credential = ClientSecretCredential(
        tenant_id= Config.AZURE_TENANT_ID,
        client_id= Config.AZURE_CLIENT_ID,
        client_secret = Config.AZURE_CLIENT_SECRET_AI
    )
    client = SecretClient(vault_url=key_vault_uri, credential=credential)
    def get_secret(secret_name):
        try:
            retrieved_secret = client.get_secret(secret_name)
            return retrieved_secret
        except Exception as e:
            raise ValueError(f"An error occurred while fetching credential: {str(e)}")

    global DBEnvironment
    DBEnvironment = environment
    global Schema
    Schema = ""

    global Azure_server
    global Azure_database
    global Azure_username
    global Azure_password

    global Azure_server_DMF
    global Azure_database_DMF
    global Azure_username_DMF
    global Azure_password_DMF

    global dbrx_sdp_host
    global dbrx_sdp_token
    global dbrx_sdp_http_path
    global dbrx_sdp_warehouseid
    global dbrx_sdp_catalog_name

    
    global INRS_server
    global INRS_database
    global INRS_username
    global INRS_password

    secret_name = Config.AZURE_DATABASE_DWH_SECRET
    cred = get_secret(secret_name)

    Azure_database = str(cred.properties.content_type).split('|')[2]
    Azure_server = str(cred.properties.content_type).split('|')[0]
    Azure_username = str(cred.properties.content_type).split('|')[1]
    Azure_password = cred.value

    secret_name = Config.AZURE_DATABASE_DMF_SECRET
    cred = get_secret(secret_name)

    Azure_database_DMF = str(cred.properties.content_type).split('|')[2]
    Azure_server_DMF = str(cred.properties.content_type).split('|')[0]
    Azure_username_DMF = str(cred.properties.content_type).split('|')[1]
    Azure_password_DMF = cred.value

    temp_cred_dbx = get_secret(Config.DBRX_SDP_SECRET_NAME)

    dbrx_sdp_host = temp_cred_dbx.properties.content_type
    dbrx_sdp_token= temp_cred_dbx.value

    dbrx_sdp_http_path = Config.DBRX_SDP_HTTP_PATH
    dbrx_sdp_warehouseid = Config.DBRX_SDP_WAREHOUSE_ID
    dbrx_sdp_catalog_name = Config.DBRX_SDP_CATALOG_NAME

    secret_name = Config.INRS_DATABASE_SECRET
    cred = get_secret(secret_name)

   
    INRS_database = str(cred.properties.content_type).split('|')[2]
    INRS_server = str(cred.properties.content_type).split('|')[0]
    INRS_username = str(cred.properties.content_type).split('|')[1]
    INRS_password = cred.value

    global gbl_DiscList_df
    gbl_DiscList_df = pd.DataFrame()

    global ExcludedCleanMFR
    ExcludedCleanMFR = [
        "GENERIC WIRE", "GENERIC - OTHER",
        "GENERIC CONDUIT", "GENERIC CONDUIT FITTINGS",
        "GENERIC CONDUIT/CONDUIT FITTINGS", "GENERIC LIGHTING", "LOT"
    ]

    global gbl_defined_generic_items
    gbl_defined_generic_items = [
        "GENERIC WIRE", "GENERIC CONDUIT",
        "GENERIC CONDUIT FITTINGS", "GENERIC CONDUIT/CONDUIT FITTINGS",
        "GENERIC LIGHTING"
    ]
    global sql_exp_matchkey
    global dbx_exp_matchkey
    # initializing Match Key variable to match across different queries while processing the queue
    sql_exp_matchkey = """
        UPPER(
            REGEXP_REPLACE(
                COALESCE(MFR_NM,'') ||
                COALESCE(MFR_PRT_NUM,'') ||
                COALESCE(ITM_LDSC,''),
                '[^A-Za-z0-9]',
                ''
            )       
        )
         """
         
    dbx_exp_matchkey = """
        UPPER(
            REGEXP_REPLACE(
            CONCAT(
                COALESCE(MFR_NM, ''),
                COALESCE(MFR_PRT_NUM, ''),
                COALESCE(ITM_LDSC, '')
            ),
        '[^A-Za-z0-9]',
        ''
        )
        )
         """
    
def get_sql_string(df, col, idx=0):
    val = df.loc[df.index[idx], col]
    val_str = str(val).strip().lower()

    if val is None or pd.isna(val) or val_str  in ["none","null","nan",""]:
        return None

    return val

#Creating a helper function for replacing AK PN and UPC with Vendor Part number - 20th April 2026
def normalize_identifiers(apn, upc, vndr_prt_num):
    """
    Normalizes APN and UPC using VNDR_PRT_NUM
    ONLY when APN or UPC are missing/null.
    Does NOT override existing values.
    """
 
    normalized_apn = apn
    normalized_upc = upc
 
    # Clean vendor value
    vndr_prt_num = str(vndr_prt_num).strip() if vndr_prt_num else None
    if not vndr_prt_num or vndr_prt_num.upper() == "NULL":
        return normalized_apn, normalized_upc
 
    # Case 1: APN missing → attempt APN from vendor part
    if (not normalized_apn or str(normalized_apn).upper() == "NULL"):
        # APN is usually alphanumeric, less strict than UPC
        normalized_apn = vndr_prt_num
 
    # Case 2: UPC missing → attempt UPC validation
    if (not normalized_upc or str(normalized_upc).upper() == "NULL"):
        validated_upc = validate_upc(vndr_prt_num)
        if validated_upc:
            normalized_upc = validated_upc
 
    return normalized_apn, normalized_upc


def calculate_upc_check_digit(upc11: str) -> int:
    """
    Calculates the check digit for an 11-digit UPC code.
    Returns an integer (0–9).
    """
    if not (upc11.isdigit() and len(upc11) == 11):
        raise ValueError("UPC must be exactly 11 digits to calculate check digit")

    digits = [int(d) for d in upc11]
    odd_sum = sum(digits[i] for i in range(0, 11, 2))
    even_sum = sum(digits[i] for i in range(1, 11, 2))
    total = (odd_sum * 3) + even_sum
    check_digit = (10 - (total % 10)) % 10
    return check_digit


def validate_upc(upc: str):
    """
    Validates a 12-digit UPC code by checking its check digit.
    Returns True if valid, False if invalid.
    """
    if upc is None:
        return None

    if not (upc.isdigit() and len(upc) >= 11):
        return None

    if len(upc) == 11:
        return str(upc)+str(calculate_upc_check_digit(upc))

    if len(upc) == 12:
        expected = calculate_upc_check_digit(upc[:11])
        actual = int(upc[-1])
        if expected == actual:
            return upc
        else:
            return None
    if len(upc) > 12:
        return None


def normalize_mfr_key(value):
    """Uppercase, strip, and remove spaces for MFR_DTL lookup and matching."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    key = str(value).upper().strip().replace(" ", "")
    return re.sub(r'^[^a-zA-Z0-9]+', '', key)


def get_clean_manufacturer_from_mdm(input_details,in_apn,in_upc, in_source_df):
    matched_record = []
    source_match = ""
    in_upc = validate_upc(in_upc)


    if str(in_apn).upper() != "NULL" and in_apn is not None:
        matched_record = in_source_df[(in_source_df['APN'].str.strip() == in_apn)]
        source_match = "APN"

    if len(matched_record) <1 and str(in_upc).upper() != "NULL" and in_upc is not None :
        # matched_record = in_source_df[
        #   (in_source_df['UPC'].str.strip() ==
        #   normalize_upc_1(trim_leading_zeros(in_upc)))
        # ]
        matched_record = in_source_df[(in_source_df['UPC'].str.strip() == in_upc)]
        source_match = "UPC"
        # if len(matched_record) <1:
        #     matched_record = in_source_df[(in_source_df['UPC'].str.strip() == in_upc)]
        #     source_match = "UPC"

    out_clean_manufacturer = None
    step_name = ""
    if len(matched_record)>0:
        step_name = source_match

        out_clean_manufacturer = matched_record.loc[matched_record.index[0]]
        log_data = str(df_to_dict(matched_record,['APN','UPC'])).replace(',','|')
        write_tracing_logs(
            ['Status','DTL_ID','APN','UPC','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
            [
                'Matched',
                input_details['DTL_ID'],
                in_apn,
                in_upc,
                "","",
                source_match,
                str(out_clean_manufacturer),
                "MappingData - "+str(log_data),"",""
            ],
            input_details['DetailLogFileName'])
    else:
        log_data = str(df_to_dict(in_source_df,['APN', 'UPC'])).replace(',','|')
        write_tracing_logs(
            ['Status','DTL_ID','APN','UPC', 'MFR',
             'DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
            [
                'NotMatched',
                input_details['DTL_ID'],
                in_apn,
                in_upc,
                "","",
                "Step 1-3",str(out_clean_manufacturer),
                "MappingData - "+str(log_data),"",""
            ],
            input_details['DetailLogFileName'])

    return out_clean_manufacturer, step_name

def get_clean_mfg_data(in_list_mfr,in_list_of_desc):
    where_clause = "1=2"
    # ============================================================================================
    if in_list_mfr:
        normalized_keys = {
            normalize_mfr_key(item)
            for item in in_list_mfr
            if normalize_mfr_key(item)
        }
        formatted_mfr = ', '.join(
            f"'{key.replace(chr(39), chr(39) * 2)}'" for key in normalized_keys
        )
        where_clause = (
            f"UPPER(REPLACE(LTRIM(RTRIM(MFR_NM)), ' ', '')) IN ({formatted_mfr}) "
            f"OR UPPER(REPLACE(LTRIM(RTRIM(CLN_MFR_NM)), ' ', '')) IN ({formatted_mfr})"
        )

    temp_sql_query = f"""
            select
                MFR_NM,
                CLN_MFR_NM
            from
                RPAO.MFR_DTL WITH (NOLOCK)
            WHERE {where_clause}
                    """ # nosec
    mfr_map_data_df = get_db_records_as_df(
        Azure_server, Azure_database,
        Azure_username, Azure_password, temp_sql_query
    )

    mfr_map_data_df['IS_MFR'] = 'Y'

    out_clean_mfg_df = pd.read_excel(
        r'Input/Uncleaned_Description_Mapping.xlsx',
        sheet_name='DesciptionMatch'
    )

    normalized_in_list_of_desc = [str(desc).replace(" ", "").upper() for desc in in_list_of_desc]

    out_clean_mfg_df = out_clean_mfg_df[
                            (out_clean_mfg_df['MFR_NM']
                             .str.replace(" ", "")
                             .str.upper()
                             .isin(normalized_in_list_of_desc)
                            )
                            |
                            (out_clean_mfg_df['CLN_MFR_NM']
                             .str.replace(" ", "")
                             .str.upper()
                             .isin(normalized_in_list_of_desc)
                            )
                        ]

    out_clean_mfg_df['IS_MFR'] = 'N'

    out_clean_mfg_df = pd.concat([out_clean_mfg_df, mfr_map_data_df], ignore_index=True)

    out_clean_mfg_df['MFR_NM'] = out_clean_mfg_df['MFR_NM'].str.upper()
    out_clean_mfg_df['CLN_MFR_NM'] = out_clean_mfg_df['CLN_MFR_NM'].str.upper()
    out_clean_mfg_df['IS_MFR'] = out_clean_mfg_df['IS_MFR'].str.upper()

    return out_clean_mfg_df



def get_manufacturer_from_po(input_details,in_po_number):
    temp_sql_query = """
        SELECT
            DISTINCT(Manufacturer) AS DISTCT_MFR
        FROM
            PoDetail PD  WITH (NOLOCK)
            JOIN PoMaster PM WITH (NOLOCK) ON PD.PoMasterId = PM.PoMasterId
        WHERE
            PM.PoNumber = ?
    """

    temp_po_data = get_db_records_as_df(
        INRS_server, INRS_database,
        INRS_username, INRS_password, temp_sql_query,(in_po_number,)
    )
    out_po_manufacturer = ""
    if (
        len(temp_po_data) == 1
        and str(temp_po_data.loc[temp_po_data.index[0], 'DISTCT_MFR']).upper() != "NULL"
        and str(temp_po_data.loc[temp_po_data.index[0], 'DISTCT_MFR']) != ""
    ):
        out_po_manufacturer = str(temp_po_data.loc[temp_po_data.index[0], 'DISTCT_MFR'])
        log_data = str(df_to_dict(temp_po_data,['DISTCT_MFR'])).replace(',','|')
        write_tracing_logs(
            ['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
            [
                'Available',
                input_details['DTL_ID'],
                "","","","","","",
                "POTable",
                out_po_manufacturer,
                "POTable - "+str(log_data),"",""
            ],
            input_details['DetailLogFileName'])

    else:
        log_data = str(df_to_dict(temp_po_data,['DISTCT_MFR'])).replace(',','|')
        write_tracing_logs(
            ['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
            [
                'NotAvailable',
                input_details['DTL_ID'],
                "","","","","","",
                "POTable",
                "",
                "POTable - "+str(log_data),
                "",
                ""
            ],
            input_details['DetailLogFileName'])

    return out_po_manufacturer



def get_clean_manufacturer_from_mgf(input_details,in_mfr,in_desc,in_source_df,is_rental):
    source_match = ""
    out_clean_manufacturer = None
    """
        Step 4: Match Using Manufacturer Name within the Mapping table.

    """
    in_mfr = normalize_mfr_key(in_mfr)
    in_desc = normalize_mfr_key(in_desc)

    matched_record = in_source_df[
        (in_source_df['CLN_MFR_NM'].str.strip().str.replace(" ","") == in_mfr) &
        (in_source_df['IS_MFR'].str.strip() == "Y")
    ]

    if len(matched_record) < 1:
        matched_record = in_source_df[
            (in_source_df['MFR_NM'].str.strip().str.replace(" ","") == in_mfr) &
            (in_source_df['IS_MFR'].str.strip() == "Y")
        ]
        source_match = input_details["Step"]+" MFR_NM"
    else:
        source_match = input_details["Step"]+" CLN_MFR_NM"

    """
        Step 5: Match Using Description within the Mapping table.
    """


    if len(matched_record) < 1 and str(in_desc).strip() != "":
        matched_record = in_source_df[
            (in_source_df['MFR_NM'].str.strip().str.replace(" ","") == in_desc) &
            (in_source_df['IS_MFR'].str.strip() == "N")
        ]
        source_match = input_details["Step"]+" DESC_MTCH"
        # if str(IsRental).upper() == "Y":
            # Flag = True # if rental need to concatenate the clean manufacturer value.

    if len(matched_record) > 0 or out_clean_manufacturer is not None:
        if out_clean_manufacturer is None:
            out_clean_manufacturer = matched_record.loc[matched_record.index[0], 'CLN_MFR_NM']
            # if Flag:
            #     out_clean_manufacturer = "RENTAL - "+out_clean_manufacturer

        log_data = str(df_to_dict(matched_record,['CLN_MFR_NM','MFR_NM','IS_MFR'])).replace(',','|')
        status = "Matched"
    else:
        log_data = str(df_to_dict(in_source_df,['CLN_MFR_NM','MFR_NM','IS_MFR'])).replace(',','|')
        status = "NotMatched"
    write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
                    [
                        status,
                        input_details['DTL_ID'],
                        "","","","",
                        in_mfr,
                        in_desc,
                        source_match,
                        out_clean_manufacturer,
                        "MappingData - "+str(log_data),
                        "",""
                    ],
                    input_details['DetailLogFileName'])

    return out_clean_manufacturer, source_match

def get_clean_mfr_from_disc_list(in_disc_list_df,in_line_desc):
    for index, row in in_disc_list_df.iterrows():
        if str(row[0]).lower() in str(in_line_desc).lower():
            return str(row[1])
    return ""


def get_clean_manufacturer(
        input_details,in_line_item_detail,in_mdm_item_master_df,
        in_list_of_mfr,in_list_of_desc,in_po_number,in_clean_mfg_df,
        in_clean_mfg_for_pomfr_df,in_po_manufacturer,
        is_mfg_query_executed,is_po_query_executed,
        is_po_mfg_query_executed,is_rental
    ):
    out_clean_manufacturer = None
    is_ai_call_needed = False
    is_identified_from_lot = False
    if len(in_mdm_item_master_df) >0:
        """
            # Get Clean MFR based on part numbers with in the MDM Item Master Table

            Step 1: Match Using Archkey Part Number.
            Step 2: Match Using UPC.
        """
        normalized_apn, normalized_upc = normalize_identifiers(
            in_line_item_detail.get("AKS_PRT_NUM"),
            in_line_item_detail.get("UPC_CD"),
            in_line_item_detail.get("VNDR_PRT_NUM")
        )
        out_clean_manufacturer, input_details["Step"] = get_clean_manufacturer_from_mdm(
            input_details,
            normalized_apn,
            normalized_upc,
            # in_line_item_detail["AKS_PRT_NUM"],
            # in_line_item_detail["UPC_CD"],
            in_mdm_item_master_df
        )




    if out_clean_manufacturer is None  or str(out_clean_manufacturer) == "":
        is_ai_call_needed = True
        """
            Step 4: Match Using MFR(Manufacturer) name within the Mapping table.
            Step 5: Match Using Description within the Mapping table.
        """
        input_details["Step"] = "Step 4-5"
        mgf_mapping_matched = False
        if len(in_clean_mfg_df) == 0 and not is_mfg_query_executed :
            is_mfg_query_executed = True
            in_clean_mfg_df = get_clean_mfg_data(in_list_of_mfr,in_list_of_desc)
        if len(in_clean_mfg_df) > 0:
            out_clean_manufacturer, input_details["Step"] = get_clean_manufacturer_from_mgf(
                input_details,
                in_line_item_detail["MFR_NM"],
                in_line_item_detail["ITM_LDSC"],
                in_clean_mfg_df,is_rental
            )
            if out_clean_manufacturer:
                mgf_mapping_matched = True
                is_ai_call_needed = False

        if out_clean_manufacturer is None or str(out_clean_manufacturer) == "":
            v_desc = re.sub(r'^[^a-zA-Z0-9]+', '', in_line_item_detail["ITM_LDSC"])

            if any(wire in v_desc for wire in Config.WIRE_TYPES):
                out_clean_manufacturer = "GENERIC WIRE"
            if re.match(r'^LOT[:;_^]', str(v_desc).upper().strip()):
                out_clean_manufacturer = "LOT"
        if out_clean_manufacturer == "LOT":
            input_details["Step"] = "LOT"
    else:


        """
            Additional Validation : once we get a manufacturer from MDM then search
            that manufacturer in the cleaning table( under unclean mfr column)
            if found then
                use the corresponding clean manufacturer for the same..
            else
                use whatever we got from mdm...
        """

        return (
            out_clean_manufacturer,
            in_clean_mfg_df,
            in_clean_mfg_for_pomfr_df,
            in_po_manufacturer,
            is_mfg_query_executed,
            is_po_query_executed,
            is_po_mfg_query_executed,
            is_ai_call_needed,
            input_details["Step"],is_identified_from_lot
        )


    if (
        (str(out_clean_manufacturer).upper() is None
         or out_clean_manufacturer == ""
         or str(out_clean_manufacturer).upper() in ExcludedCleanMFR
        )
        and str(in_po_number) != ""
        and not mgf_mapping_matched):
        if str(out_clean_manufacturer).upper() == "LOT":
            is_identified_from_lot = True
            is_ai_call_needed = False
        else:
            is_ai_call_needed = True

        temp_mfr = out_clean_manufacturer
        out_clean_manufacturer = None
        """
            Step 6: Try to Match using PO Manufacturer
        """

        if in_po_manufacturer == "" and not is_po_query_executed :
            is_po_query_executed = True
            in_po_manufacturer = get_manufacturer_from_po(input_details,in_po_number)

        if in_po_manufacturer != "":
            if not is_po_mfg_query_executed :
                is_po_mfg_query_executed = True
                in_clean_mfg_for_pomfr_df = get_clean_mfg_data([in_po_manufacturer],in_list_of_desc)

                if len(in_clean_mfg_for_pomfr_df) >0:

                    out_clean_manufacturer, input_details["Step"] = get_clean_manufacturer_from_mgf(
                        input_details,
                        in_po_manufacturer,
                        "",
                        in_clean_mfg_for_pomfr_df,
                        is_rental
                    )


        if out_clean_manufacturer is None or out_clean_manufacturer == "":
            out_clean_manufacturer = temp_mfr
        else:
            input_details["Step"] = "Step -6"
        if str(out_clean_manufacturer).upper() != "LOT" and is_identified_from_lot:
            is_ai_call_needed = False
        else:
            is_ai_call_needed = True

    if out_clean_manufacturer is None or out_clean_manufacturer == "":
        """
            Step 7 : Additional Conditions:
                1. In the excel which has description list, add another sheet. This sheet will have
                   Search term, CLN Manufacturer.
                2. The search term needs to be searched in the description.
                3. Before searching first sort the search terms in the order of highest
                   length first.For example, if SOUTHWIRE INFRASTRUCTURE and SOUTHWIRE are
                   2 search terms..So 1st one having greater length will be searched first.
                4. As soon as a search term is found the loop will break and the CLN Manufacturer
                   will be assigned to the line item.
        """
        input_details["Step"] = "Step 7"
        if len(gbl_DiscList_df) == 0:
            get_description_list_as_dict()
        line_desc = in_line_item_detail["ITM_LDSC"]
        out_clean_manufacturer = get_clean_mfr_from_disc_list(gbl_DiscList_df,line_desc)

    if out_clean_manufacturer is None or out_clean_manufacturer == "":
        # if str(IsRental).upper() == "Y":
        #     out_clean_manufacturer = "RENTAL - "+str(os.getenv('DefaultManufacturer'))
        # else:
        out_clean_manufacturer = Config.DEFAULT_MANUFACTURER

    return (
        out_clean_manufacturer,
        in_clean_mfg_df,
        in_clean_mfg_for_pomfr_df,
        in_po_manufacturer,
        is_mfg_query_executed,
        is_po_query_executed,
        is_po_mfg_query_executed,
        is_ai_call_needed,
        input_details["Step"],
        is_identified_from_lot
    )

def trim_leading_zeros(input_string):

    if isinstance(input_string, str):
        return input_string.lstrip('0')
    return input_string

def normalize_upc_1(upc_code):
    upc_code = str(upc_code)
    if upc_code.upper() == "NULL":
        return upc_code
    if len(upc_code) < 12:
        return upc_code.zfill(12)
    elif len(upc_code) > 12:
        return upc_code[:12]
    else:
        return upc_code

def normalize_upc_2(upc_code):
    upc_code = str(upc_code)
    if upc_code.upper() == "NULL":
        return upc_code
    if len(upc_code) < 11:
        return upc_code.zfill(12)
    elif len(upc_code) > 11:
        return "0"+upc_code[:11]
    else:
        return "0" + upc_code


def get_aiml_trainable_table_data(input_details,in_list_of_aks,in_list_of_upc,in_list_of_mpn):
    conditions = []

    if in_list_of_aks:
        formatted_aks = formatted_aks = ', '.join(
                        "'" + str(item).replace("'", "") + "'"
                        for item in in_list_of_aks)
        conditions.append(f"AKS_PRT_NUM IN ({formatted_aks})")

    if in_list_of_upc:
        # formatted_UPC = ', '.join(
        #    f"'{normalize_upc_1(trim_leading_zeros(item))}'"
        #    for item in in_listOfUPC)
        # conditions.append(f"UPC_CD IN ({formatted_UPC})")
        formatted_upc = ', '.join(f"'{validate_upc(item)}'" for item in in_list_of_upc)
        conditions.append(f"UPC_CD IN ({formatted_upc})")


        # formatted_UPC = ', '.join(f"'{item}'" for item in in_listOfUPC)
        # conditions.append(f"UPC_CD IN ({formatted_UPC})")


    where_clause = " OR ".join(conditions) if conditions else "1=2"

    temp_sql_query = f"""
            Select
                IPR.SRC_NM,
                MFR_NM,
                MFR_PRT_NUM As MPN,
                AKS_PRT_NUM As APN,
                UPC_CD As UPC,
                UNSPSC_CD
            from AIML.IVCE_XCTN_LLM_TRNL_MFR_REF AS IMR WITH (NOLOCK)
            JOIN AIML.IVCE_XCTN_LLM_TRNL_PRDT_REF AS IPR WITH (NOLOCK)
            on IMR.IVCE_XCTN_LLM_TRNL_MFR_REF_UID = IPR.IVCE_XCTN_LLM_TRNL_MFR_REF_UID
            WHERE {where_clause}
            """ # nosec

    mdm_item_master_df = get_db_records_as_df(
        Azure_server, Azure_database,
        Azure_username, Azure_password, temp_sql_query
    )
    return mdm_item_master_df

def update_trkg_and_dtl(
        clean_manufacturer,
        is_ai_call_needed,
        if_identified_step_name,
        processed_status,
        is_identified_from_lot,
        match_key,
        ivce_num,
        hdr_id
    ):
    classification_id = ""
    verification_status = ""

    if str(processed_status).lower() != "false":

        is_ai_call_needed = False
        rental_comment = ""
        verification_comment = ""
        if 'none' == str(processed_status.loc[processed_status.index[0], 'RNTL_IND']).lower():
            rental_comment = "--"
        if 'none' == str(processed_status.loc[processed_status.index[0], 'IVCE_VRFN_IND']).lower():
            verification_comment = "--"
        temp_sql_query = f"""
                UPDATE RPAO.IVCE_DTL WITH (ROWLOCK)
                SET
                    CLN_MFR_AI_NM = ?,
                    CLN_MFR_PRT_NUM = ?,
                    CLN_AKS_PRT_NUM = ?,                  
                    CLN_UPC_NUM = ?,
                    CLN_UNSPSC_CD = ?,
                    CLN_DESC_LDSC = ?,
                    IVCE_LNE_STAT = '{str(
                        processed_status.loc[
                            processed_status.index[0], 'IVCE_LNE_STAT'
                        ]
                    )}',
                    {verification_comment}IVCE_VRFN_IND = '{str(
                        processed_status.loc[
                            processed_status.index[0], 'IVCE_VRFN_IND'
                        ]
                    )}',
                    REC_UPDD_BY_ID = 'PY-SRDC',
                    REC_UPDD_DTTM = GETDATE(),
                    {rental_comment}RNTL_IND = '{str(
                        processed_status.loc[
                            processed_status.index[0], 'RNTL_IND'
                        ]
                    )}',
                    CTGY_ID = '{str(processed_status.loc[processed_status.index[0], 'CTGY_ID'])}'
                WHERE
                    IVCE_HDR_ID = '{hdr_id}'
                    AND IVCE_NUM = '{ivce_num}'
                    AND IVCE_LNE_STAT IS NULL
                    AND {sql_exp_matchkey} = UPPER(
                            REPLACE('{match_key}', ' ', '')
                        )
            """ # nosec
        params = (get_sql_string(processed_status, 'CLN_MFR_AI_NM'),get_sql_string(processed_status, 'CLN_MFR_PRT_NUM'),
                  get_sql_string(processed_status, 'CLN_AKS_PRT_NUM'),get_sql_string(processed_status, 'CLN_UPC_NUM'),
                  get_sql_string(processed_status, 'CLN_UNSPSC_CD'),get_sql_string(processed_status, 'CLN_DESC_LDSC'))
        
        temp_dbx_query = f"""
                    UPDATE {dbrx_sdp_catalog_name}.rpao_silver.ivce_dtl
                    SET
                    CLN_MFR_AI_NM = ?,
                    CLN_MFR_PRT_NUM = ?,
                    CLN_AKS_PRT_NUM = ?,
                    CLN_UPC_NUM = ?,
                    CLN_UNSPSC_CD = ?,
                    CLN_DESC_LDSC = ?,
                    IVCE_LNE_STAT = '{str(processed_status.loc[processed_status.index[0], "IVCE_LNE_STAT"])}',
                    {verification_comment}
                    IVCE_VRFN_IND = '{str(processed_status.loc[processed_status.index[0], "IVCE_VRFN_IND"])}',
                    REC_UPDD_BY_ID = 'PY-SRDC',
                    REC_UPDD_DTTM = current_timestamp(),
                    {rental_comment}
                    RNTL_IND = '{str(processed_status.loc[processed_status.index[0], "RNTL_IND"])}',
                    CTGY_ID = '{str(processed_status.loc[processed_status.index[0], "CTGY_ID"])}'
                WHERE
                    IVCE_HDR_ID = '{hdr_id}'
                    AND IVCE_NUM = '{ivce_num}'
                    AND IVCE_LNE_STAT IS NULL
                    AND {dbx_exp_matchkey} = upper(replace('{match_key}', ' ', ''))
                """
        # time.sleep(0.1)
        # set_db_records(Azure_server, Azure_database, Azure_username, Azure_password,
        #  temp_sql_query)

    elif isinstance(clean_manufacturer, str):
        clean_manufacturer = clean_manufacturer.upper()

        if (
            clean_manufacturer in [
                'FREIGHT','LABOR','FEE','TAX',
                'LOT','AP ADJUSTMENT','DISCOUNTS'
            ]
            or  "GENERIC" in clean_manufacturer
            or is_identified_from_lot
        ):
            verification_status = "N"
            temp_mfr = clean_manufacturer
            if is_identified_from_lot:
                temp_mfr = "LOT"
            if "GENERIC" in clean_manufacturer:
                temp_mfr = "GENERIC - OTHER"
                if clean_manufacturer in gbl_defined_generic_items:
                    temp_mfr = clean_manufacturer.strip()
        else:
            temp_mfr = "MATERIAL"




        temp_sql_query = (
            "SELECT CTGY_ID FROM AIML.IVCE_XCTN_CLSFR_CTGY_DTL "
            "WHERE CTGY_NM = ? ORDER BY IVCE_XCTN_CLSFR_CTGY_DTL_UID ASC")
        category_list = get_db_records_as_df(
            Azure_server, Azure_database,
            Azure_username, Azure_password, temp_sql_query,(temp_mfr,)
        )
        classification_id = str(category_list.loc[category_list.index[0], 'CTGY_ID'])

        v_status = "AI-PENDING"
        if str(clean_manufacturer) == "LOT":
            is_ai_call_needed = True

        if not is_ai_call_needed :
            v_status = "RC-RPA"
            verification_status = "N"

        temp_sql_query = f"""
                UPDATE RPAO.IVCE_DTL WITH (ROWLOCK)
                SET CLN_MFR_AI_NM = ?,
                    IVCE_LNE_STAT = ?,
                    IVCE_VRFN_IND = ?,
                    REC_UPDD_BY_ID = 'PY-SRDC',
                    REC_UPDD_DTTM = GETDATE(),
                    CTGY_ID = ?
                WHERE IVCE_NUM = ?
                    AND {sql_exp_matchkey} = UPPER(
                                    REPLACE(?, ' ', '')
                                )
                    """
        
        params = (clean_manufacturer,v_status,verification_status,
                  classification_id,ivce_num,match_key)
        
        temp_dbx_query = f"""
            UPDATE {dbrx_sdp_catalog_name}.rpao_silver.ivce_dtl
            SET
                CLN_MFR_AI_NM = ?,
                IVCE_LNE_STAT = ?,
                IVCE_VRFN_IND = ?,
                REC_UPDD_BY_ID = 'PY-SRDC',
                REC_UPDD_DTTM = current_timestamp(),
                CTGY_ID = ?
            WHERE
                IVCE_NUM = ?
                AND {dbx_exp_matchkey} = upper(replace(?, ' ', ''))
            """


    elif isinstance(clean_manufacturer, pd.Series):
        verification_status = "N"
        if "GENERIC" in str(clean_manufacturer['MFR_NM']).upper():
            temp_mfr = "GENERIC - OTHER"
            if str(clean_manufacturer['MFR_NM']).upper() in gbl_defined_generic_items:
                temp_mfr = str(clean_manufacturer['MFR_NM']).upper().strip()
        else:
            temp_mfr = "MATERIAL"

        temp_sql_query =(
            "select CTGY_ID "
            "from AIML.IVCE_XCTN_CLSFR_CTGY_DTL "
            "where CTGY_NM = ? "
            "ORDER BY IVCE_XCTN_CLSFR_CTGY_DTL_UID ASC"
        )
        category_list = get_db_records_as_df(
            Azure_server, Azure_database,
            Azure_username, Azure_password, temp_sql_query,(temp_mfr,)
        )
        classification_id = str(category_list.loc[category_list.index[0], 'CTGY_ID'])

        if str(clean_manufacturer['SRC_NM']) != "RPAO_IVCE_DTL":
            verification_status = 'Y'

        is_ai_call_needed = False
        temp_sql_query = f"""
                UPDATE RPAO.IVCE_DTL WITH (ROWLOCK)
                SET
                    CLN_MFR_AI_NM = ?,
                    CLN_MFR_PRT_NUM = ?,
                    CLN_AKS_PRT_NUM = ?,
                    CLN_UPC_NUM = ?,
                    CLN_UNSPSC_CD = ?,
                    IVCE_LNE_STAT = 'RC-RPA',
                    IVCE_VRFN_IND = ?,
                    REC_UPDD_BY_ID = 'PY-SRDC',
                    REC_UPDD_DTTM = GETDATE(),
                    CTGY_ID = ?
                WHERE IVCE_NUM = ?
                    AND  {sql_exp_matchkey}   =  UPPER(
                                                        REPLACE(?, ' ', '')
                                                    )
                    """
        params = (clean_manufacturer['MFR_NM'],clean_manufacturer['MPN'],clean_manufacturer['APN'],
                  clean_manufacturer['UPC'],clean_manufacturer['UNSPSC_CD'],verification_status,
                  classification_id,ivce_num,match_key)
        
        temp_dbx_query = f"""
        UPDATE {dbrx_sdp_catalog_name}.rpao_silver.ivce_dtl
        SET
            CLN_MFR_AI_NM = ?,
            CLN_MFR_PRT_NUM = ?,
            CLN_AKS_PRT_NUM = ?,
            CLN_UPC_NUM = ?,
            CLN_UNSPSC_CD = ?,
            IVCE_LNE_STAT = 'RC-RPA',
            IVCE_VRFN_IND = ?,
            REC_UPDD_BY_ID = 'PY-SRDC',
            REC_UPDD_DTTM = current_timestamp(),
            CTGY_ID = ?
        WHERE
            IVCE_NUM = ?
            AND {dbx_exp_matchkey} = upper(replace(?, ' ', ''))
        """

    if str(processed_status).lower() != "false":
        write_tracing_logs(
            ['Action', 'HdrId', 'IvceNum', 'MatchKey', 'ParentDTLID', 'ParentStat'],
            [
                'COPY_FROM_PARENT',
                hdr_id,
                ivce_num,
                match_key,
                str(processed_status.loc[processed_status.index[0], 'IVCE_DTL_UID']),
                str(processed_status.loc[processed_status.index[0], 'IVCE_LNE_STAT'])
            ],
            "PreProcessedLog_" + datetime.now().strftime("%Y-%m-%d-%H")
        )
    time.sleep(0.1)
    set_db_records(Azure_server, Azure_database, Azure_username,
                   Azure_password, temp_sql_query, params)
    execute_dbx_query(
            dbrx_sdp_host,dbrx_sdp_token,dbrx_sdp_http_path,dbrx_sdp_warehouseid,temp_dbx_query,params)


    temp_sql_query = f"""
            SELECT
                IVCE_DTL_UID
            FROM RPAO.IVCE_DTL WITH (NOLOCK)
            WHERE
                IVCE_NUM = ?
                AND {sql_exp_matchkey} = UPPER(
                                REPLACE(?, ' ', '')
                            )
                    """
    params = (ivce_num,match_key)
    
    list_of_dtl_ids_df = get_db_records_as_df(
        Azure_server,
        Azure_database, Azure_username,
        Azure_password, temp_sql_query,params
    )
    
    temp_duplicate_dtl_ids = []
    for id_index, row in list_of_dtl_ids_df.iterrows():
        temp_dtl_id = str(row['IVCE_DTL_UID'])
        temp_duplicate_dtl_ids.append(str(temp_dtl_id))

        if str(processed_status).lower() != "false":
            temp_sql_query = """
                                UPDATE T
                                    SET
                                        T.IVCE_CLN_MFR_NM_CONFDC_PERC =
                                            S.IVCE_CLN_MFR_NM_CONFDC_PERC,
                                        T.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC =
                                            S.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                                        T.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC =
                                            S.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                                        T.IVCE_CLN_UPC_NUM_CONFDC_PERC =
                                            S.IVCE_CLN_UPC_NUM_CONFDC_PERC,
                                        T.IVCE_CLN_UNSPSC_CONFDC_PERC =
                                            S.IVCE_CLN_UNSPSC_CONFDC_PERC,
                                        T.IVCE_CLN_MFR_NM_IDFN_STEP_NM =
                                            S.IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                                        T.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM=
                                            S.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                                        T.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM=
                                            S.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                                        T.IVCE_CLN_UPC_IDFN_STEP_NM =
                                            S.IVCE_CLN_UPC_IDFN_STEP_NM,
                                        T.IVCE_CLN_UNSPSC_IDFN_STEP_NM =
                                            S.IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                                        T.IVCE_USR_CMNT_DESC =
                                            S.IVCE_USR_CMNT_DESC,
                                        T.IVCE_ISS_CTGY_VAL =
                                            S.IVCE_ISS_CTGY_VAL,
                                        T.IVCE_ADT_LG_DESC =
                                            S.IVCE_ADT_LG_DESC,
                                        T.IVCE_MNL_UPD_DESC =
                                            S.IVCE_MNL_UPD_DESC,
                                        T.PRNT_IVCE_DTL_ID =
                                            S.PRNT_IVCE_DTL_ID,
                                        T.IVCE_AI_XCTD_DAT_DESC =
                                            S.IVCE_AI_XCTD_DAT_DESC,
                                        T.IVCE_CLN_CTGY_IDFN_STEP_NM =
                                            S.IVCE_CLN_CTGY_IDFN_STEP_NM,
                                        T.IVCE_AI_SRCH_URL_LDSC =
                                            S.IVCE_AI_SRCH_URL_LDSC,
                                        T.REC_UPDD_DTTM =
                                            GETDATE(),
                                        T.REC_UPDD_BY_ID =
                                            'PY-SRDC'
                                    FROM RPAO.IVCE_TRKG_MSTR T
                                    JOIN (
                                        SELECT
                                            ? AS IVCE_DTL_ID,
                                            IVCE_CLN_MFR_NM_CONFDC_PERC,
                                            IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                                            IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                                            IVCE_CLN_UPC_NUM_CONFDC_PERC,
                                            IVCE_CLN_UNSPSC_CONFDC_PERC,
                                            IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                                            IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                                            IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                                            IVCE_CLN_UPC_IDFN_STEP_NM,
                                            IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                                            IVCE_USR_CMNT_DESC,
                                            IVCE_ISS_CTGY_VAL,
                                            IVCE_ADT_LG_DESC,
                                            IVCE_MNL_UPD_DESC,
                                            ? AS PRNT_IVCE_DTL_ID,
                                            IVCE_AI_XCTD_DAT_DESC,
                                            IVCE_CLN_CTGY_IDFN_STEP_NM,
                                            IVCE_AI_SRCH_URL_LDSC
                                        FROM RPAO.IVCE_TRKG_MSTR WITH (NOLOCK)
                                        WHERE IVCE_DTL_ID = ?
                                    ) S ON T.IVCE_DTL_ID = S.IVCE_DTL_ID;
                                IF @@ROWCOUNT = 0
                                BEGIN
                                    INSERT INTO RPAO.IVCE_TRKG_MSTR WITH (ROWLOCK) (
                                        IVCE_DTL_ID,
                                        IVCE_CLN_MFR_NM_CONFDC_PERC,
                                        IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                                        IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                                        IVCE_CLN_UPC_NUM_CONFDC_PERC,
                                        IVCE_CLN_UNSPSC_CONFDC_PERC,
                                        IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                                        IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                                        IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                                        IVCE_CLN_UPC_IDFN_STEP_NM,
                                        IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                                        REC_CRTD_DTTM,
                                        REC_CRTD_BY_ID,
                                        IVCE_USR_CMNT_DESC,
                                        IVCE_ISS_CTGY_VAL,
                                        IVCE_ADT_LG_DESC,
                                        IVCE_MNL_UPD_DESC,
                                        PRNT_IVCE_DTL_ID,
                                        IVCE_AI_XCTD_DAT_DESC,
                                        IVCE_CLN_CTGY_IDFN_STEP_NM,
                                        IVCE_AI_SRCH_URL_LDSC
                                    )
                                    SELECT
                                        ?,
                                        IVCE_CLN_MFR_NM_CONFDC_PERC,
                                        IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                                        IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                                        IVCE_CLN_UPC_NUM_CONFDC_PERC,
                                        IVCE_CLN_UNSPSC_CONFDC_PERC,
                                        IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                                        IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                                        IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                                        IVCE_CLN_UPC_IDFN_STEP_NM,
                                        IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                                        GETDATE(),
                                        'PY-SRDC',
                                        IVCE_USR_CMNT_DESC,
                                        IVCE_ISS_CTGY_VAL,
                                        IVCE_ADT_LG_DESC,
                                        IVCE_MNL_UPD_DESC,
                                        ?,
                                        IVCE_AI_XCTD_DAT_DESC,
                                        IVCE_CLN_CTGY_IDFN_STEP_NM,
                                        IVCE_AI_SRCH_URL_LDSC
                                    FROM RPAO.IVCE_TRKG_MSTR WITH (NOLOCK)
                                    WHERE IVCE_DTL_ID = ?;
                                END
                            """
            temp_dbx_query = f"""
                        MERGE INTO {dbrx_sdp_catalog_name}.rpao_silver.ivce_trkg_mstr AS T
                        USING (
                            SELECT
                                ? AS IVCE_DTL_ID,
                                IVCE_CLN_MFR_NM_CONFDC_PERC,
                                IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                                IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                                IVCE_CLN_UPC_NUM_CONFDC_PERC,
                                IVCE_CLN_UNSPSC_CONFDC_PERC,
                                IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                                IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                                IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                                IVCE_CLN_UPC_IDFN_STEP_NM,
                                IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                                IVCE_USR_CMNT_DESC,
                                IVCE_ISS_CTGY_VAL,
                                IVCE_ADT_LG_DESC,
                                IVCE_MNL_UPD_DESC,
                                ? AS PRNT_IVCE_DTL_ID,
                                IVCE_AI_XCTD_DAT_DESC,
                                IVCE_CLN_CTGY_IDFN_STEP_NM,
                                IVCE_AI_SRCH_URL_LDSC
                            FROM {dbrx_sdp_catalog_name}.rpao_silver.ivce_trkg_mstr
                            WHERE IVCE_DTL_ID = ?
                        ) AS S
                        ON T.IVCE_DTL_ID = S.IVCE_DTL_ID

                        WHEN MATCHED THEN UPDATE SET
                            T.IVCE_CLN_MFR_NM_CONFDC_PERC = S.IVCE_CLN_MFR_NM_CONFDC_PERC,
                            T.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC = S.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                            T.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC = S.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                            T.IVCE_CLN_UPC_NUM_CONFDC_PERC = S.IVCE_CLN_UPC_NUM_CONFDC_PERC,
                            T.IVCE_CLN_UNSPSC_CONFDC_PERC = S.IVCE_CLN_UNSPSC_CONFDC_PERC,
                            T.IVCE_CLN_MFR_NM_IDFN_STEP_NM = S.IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                            T.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM = S.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                            T.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM = S.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                            T.IVCE_CLN_UPC_IDFN_STEP_NM = S.IVCE_CLN_UPC_IDFN_STEP_NM,
                            T.IVCE_CLN_UNSPSC_IDFN_STEP_NM = S.IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                            T.IVCE_USR_CMNT_DESC = S.IVCE_USR_CMNT_DESC,
                            T.IVCE_ISS_CTGY_VAL = S.IVCE_ISS_CTGY_VAL,
                            T.IVCE_ADT_LG_DESC = S.IVCE_ADT_LG_DESC,
                            T.IVCE_MNL_UPD_DESC = S.IVCE_MNL_UPD_DESC,
                            T.PRNT_IVCE_DTL_ID = S.PRNT_IVCE_DTL_ID,
                            T.IVCE_AI_XCTD_DAT_DESC = S.IVCE_AI_XCTD_DAT_DESC,
                            T.IVCE_CLN_CTGY_IDFN_STEP_NM = S.IVCE_CLN_CTGY_IDFN_STEP_NM,
                            T.IVCE_AI_SRCH_URL_LDSC = S.IVCE_AI_SRCH_URL_LDSC,
                            T.REC_UPDD_DTTM = current_timestamp(),
                            T.REC_UPDD_BY_ID = 'PY-SRDC'

                        WHEN NOT MATCHED THEN INSERT (
                            IVCE_DTL_ID,
                            IVCE_CLN_MFR_NM_CONFDC_PERC,
                            IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                            IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                            IVCE_CLN_UPC_NUM_CONFDC_PERC,
                            IVCE_CLN_UNSPSC_CONFDC_PERC,
                            IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                            IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                            IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                            IVCE_CLN_UPC_IDFN_STEP_NM,
                            IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                            REC_CRTD_DTTM,
                            REC_CRTD_BY_ID,
                            IVCE_USR_CMNT_DESC,
                            IVCE_ISS_CTGY_VAL,
                            IVCE_ADT_LG_DESC,
                            IVCE_MNL_UPD_DESC,
                            PRNT_IVCE_DTL_ID,
                            IVCE_AI_XCTD_DAT_DESC,
                            IVCE_CLN_CTGY_IDFN_STEP_NM,
                            IVCE_AI_SRCH_URL_LDSC
                        )
                        VALUES (
                            ?,
                            S.IVCE_CLN_MFR_NM_CONFDC_PERC,
                            S.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                            S.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                            S.IVCE_CLN_UPC_NUM_CONFDC_PERC,
                            S.IVCE_CLN_UNSPSC_CONFDC_PERC,
                            S.IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                            S.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                            S.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                            S.IVCE_CLN_UPC_IDFN_STEP_NM,
                            S.IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                            current_timestamp(),
                            'PY-SRDC',
                            S.IVCE_USR_CMNT_DESC,
                            S.IVCE_ISS_CTGY_VAL,
                            S.IVCE_ADT_LG_DESC,
                            S.IVCE_MNL_UPD_DESC,
                            ?,
                            S.IVCE_AI_XCTD_DAT_DESC,
                            S.IVCE_CLN_CTGY_IDFN_STEP_NM,
                            S.IVCE_AI_SRCH_URL_LDSC
                        )
                        """
            params=(temp_dtl_id,
                    str(processed_status.loc[processed_status.index[0], "IVCE_DTL_UID"]),
                    str(processed_status.loc[processed_status.index[0], "IVCE_DTL_UID"]),
                    temp_dtl_id,
                    str(processed_status.loc[processed_status.index[0], "IVCE_DTL_UID"]),
                    str(processed_status.loc[processed_status.index[0], "IVCE_DTL_UID"]))
            set_db_records(
                Azure_server, Azure_database,
                Azure_username, Azure_password, temp_sql_query, params
            )
            execute_dbx_query(
            dbrx_sdp_host,dbrx_sdp_token,dbrx_sdp_http_path,dbrx_sdp_warehouseid,temp_dbx_query,params)

            


        elif if_identified_step_name in ['APN', 'UPC', 'LOT', 'NM']:

            temp_if_identified_step_name = "RPA-"+if_identified_step_name
            v_other_field = temp_if_identified_step_name
            v_other_perc= 100
            if (temp_if_identified_step_name == 'RPA-LOT'
                or temp_if_identified_step_name == "RPA-NM"):
                v_other_field = "RPA-UNDEFINED"
                v_other_perc = 0

            temp_sql_query = """
                                SELECT IVCE_TRKG_MSTR_UID
                                FROM [RPAO].[IVCE_TRKG_MSTR]  WITH (NOLOCK)
                                WHERE IVCE_DTL_ID = ?
                            """
            tracking_record = get_db_records_as_df(
                Azure_server, Azure_database,
                Azure_username, Azure_password, temp_sql_query,(temp_dtl_id,)
            )
            if len(tracking_record) >0:
                temp_sql_query = """
                                    UPDATE [RPAO].[IVCE_TRKG_MSTR] WITH (ROWLOCK)
                                    SET
                                        IVCE_CLN_MFR_NM_CONFDC_PERC = 100,
                                        IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC = ?,
                                        IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC = ?,
                                        IVCE_CLN_UPC_NUM_CONFDC_PERC = ?,
                                        IVCE_CLN_UNSPSC_CONFDC_PERC = ?,
                                        IVCE_CLN_MFR_NM_IDFN_STEP_NM = ?,
                                        IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM = ?,
                                        IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM = ?,
                                        IVCE_CLN_UPC_IDFN_STEP_NM = ?,
                                        IVCE_CLN_UNSPSC_IDFN_STEP_NM = ?,
                                        IVCE_CLN_CTGY_IDFN_STEP_NM = ?,
                                        REC_UPDD_DTTM = GETDATE(),REC_UPDD_BY_ID = 'PY-SRDC'
                                    where IVCE_TRKG_MSTR_UID = ?
                                """
                params = (v_other_perc,v_other_perc,v_other_perc,
                          v_other_perc,temp_if_identified_step_name,
                          v_other_field,v_other_field,v_other_field,v_other_field,
                          temp_if_identified_step_name,int(tracking_record.iloc[0, 0]))
                temp_dbx_query = f"""
                        UPDATE {dbrx_sdp_catalog_name}.rpao_silver.ivce_trkg_mstr
                        SET
                            IVCE_CLN_MFR_NM_CONFDC_PERC = 100,
                            IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC = ?,
                            IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC = ?,
                            IVCE_CLN_UPC_NUM_CONFDC_PERC = ?,
                            IVCE_CLN_UNSPSC_CONFDC_PERC = ?,
                            IVCE_CLN_MFR_NM_IDFN_STEP_NM = ?,
                            IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM = ?,
                            IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM = ?,
                            IVCE_CLN_UPC_IDFN_STEP_NM = ?,
                            IVCE_CLN_UNSPSC_IDFN_STEP_NM = ?,
                            IVCE_CLN_CTGY_IDFN_STEP_NM = ?,
                            REC_UPDD_DTTM = current_timestamp(),
                            REC_UPDD_BY_ID = 'PY-SRDC'
                        WHERE
                            IVCE_TRKG_MSTR_UID = ?
                        """
            else:
                temp_sql_query = """
                                    INSERT INTO [RPAO].[IVCE_TRKG_MSTR] WITH (ROWLOCK)
                                        ([IVCE_DTL_ID],[IVCE_CLN_MFR_NM_CONFDC_PERC],[IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC],[IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC],[IVCE_CLN_UPC_NUM_CONFDC_PERC]
                                        ,[IVCE_CLN_UNSPSC_CONFDC_PERC],[IVCE_CLN_MFR_NM_IDFN_STEP_NM],[IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM],[IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM]
                                        ,[IVCE_CLN_UPC_IDFN_STEP_NM],[IVCE_CLN_UNSPSC_IDFN_STEP_NM],[REC_CRTD_DTTM],[REC_CRTD_BY_ID],[REC_UPDD_DTTM],[REC_UPDD_BY_ID])
                                    VALUES
                                        (?,
                                        100,?,?,?,?,
                                        ?,?,?,?,?,
                                        GETDATE(),'PY-SRDC',GETDATE(),'PY-SRDC')
                                """
                temp_dbx_query = f"""
                        INSERT INTO {dbrx_sdp_catalog_name}.rpao_silver.ivce_trkg_mstr (
                            IVCE_DTL_ID,
                            IVCE_CLN_MFR_NM_CONFDC_PERC,
                            IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                            IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                            IVCE_CLN_UPC_NUM_CONFDC_PERC,
                            IVCE_CLN_UNSPSC_CONFDC_PERC,
                            IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                            IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                            IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                            IVCE_CLN_UPC_IDFN_STEP_NM,
                            IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                            REC_CRTD_DTTM,
                            REC_CRTD_BY_ID,
                            REC_UPDD_DTTM,
                            REC_UPDD_BY_ID
                        )
                        VALUES (
                            ?,
                            100,
                            ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            current_timestamp(),
                            'PY-SRDC',
                            current_timestamp(),
                            'PY-SRDC'
                        )
                        """
                params = (temp_dtl_id,v_other_perc,v_other_perc,v_other_perc,v_other_perc,
                          temp_if_identified_step_name,
                          v_other_field,v_other_field,v_other_field,v_other_field)
            set_db_records(
                Azure_server, Azure_database,
                Azure_username, Azure_password, temp_sql_query, params
            )
            execute_dbx_query(dbrx_sdp_host,dbrx_sdp_token,dbrx_sdp_http_path,dbrx_sdp_warehouseid,temp_dbx_query,params)

    return is_ai_call_needed, temp_duplicate_dtl_ids

def update_api_error_invoice_dtl(detail_id_list,status):
    if not detail_id_list:
        return
    detail_id_list = "(" + ",".join(f"'{v}'" for v in detail_id_list) + ")"
    temp_sql_query = f"""
            UPDATE RPAO.IVCE_DTL WITH (ROWLOCK)
            SET
                IVCE_LNE_STAT = '{status}',
                REC_UPDD_BY_ID = 'PY-SRDC',
                REC_UPDD_DTTM = GETDATE()
            WHERE
                IVCE_DTL_UID IN {detail_id_list}
                    """ # nosec
    
    temp_dbx_query = f"""
        UPDATE {dbrx_sdp_catalog_name}.rpao_silver.ivce_dtl
        SET
            IVCE_LNE_STAT = '{status}',
            REC_UPDD_BY_ID = 'PY-SRDC',
            REC_UPDD_DTTM = current_timestamp()
        WHERE
            IVCE_DTL_UID IN {detail_id_list}
        """

    set_db_records(Azure_server, Azure_database, Azure_username, Azure_password, temp_sql_query)
    execute_dbx_query(
            dbrx_sdp_host,dbrx_sdp_token,dbrx_sdp_http_path,dbrx_sdp_warehouseid,temp_dbx_query)

def is_discount_line_strict(description: str):
    """
    Returns True only if the line contains exclusively 'promotion(s)', 'discount(s)', or 'rebate(s)'
    and minor connectors like 'and', '&', or commas.
    """
    if not description:
        return False

    text = str(description).lower()
    # Remove punctuation except & and commas
    text = re.sub(r"[^\w\s&,]", "", text)

    # Split into individual words
    words = re.findall(r'\w+|&', text)

    # Allowed words
    allowed_words = {
        'promotion', 'promotions',
        'discount', 'discounts',
        'rebate', 'rebates'
    }

    # Check if every word is allowed
    return all(word in allowed_words for word in words) and any(
        w in words for w in [
            'promotion', 'promotions',
            'discount', 'discounts',
            'rebate', 'rebates'
        ]
    )

def identify_discount_item(description):
    description = str(description).lower().replace("and"," ").replace("&"," ")
    if is_discount_line_strict(description):
        return "DISCOUNTS"
    return ""

def flatten_list_of_lists_safe(lst):
    flat = []
    for sub in lst:
        if isinstance(sub, (list, tuple, set)):
            flat.extend(sub)
        elif sub is None:
            continue  # skip
        else:
            flat.append(sub)
    return flat

def dedupe_preserve_order(values):
    seen = set()
    deduped_values = []
    for value in values:
        normalized_value = str(value).strip()
        if not normalized_value or normalized_value in seen:
            continue
        seen.add(normalized_value)
        deduped_values.append(normalized_value)
    return deduped_values

def clean_up_engine(
        hdr_id,
        po_num,env,is_rental,
        source_value,invoice_details_df,
        input_details,ai_detail_id_list,bulk_ai_call
    ):
    hdr_start_time = time.perf_counter()
    error_flag = False
    error_message = ""
    is_has_detail_ids=False
    list_detail_id = []
    api_response = {}
    duplicate_dtl_ids = []

    write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
                         ["Process started for : "+ hdr_id,"","","","","","","","","","","",""],
                         input_details['DetailLogFileName'])

    if source_value == "HEADER":
        initialize_variable(env)
        temp_sql_query = """
            WITH DistinctDesc AS (
                SELECT
                    IVCE_HDR_ID,
                    IVCE_DTL_UID,
                    ITM_LDSC,
                    MFR_NM,
                    MFR_PRT_NUM,
                    VNDR_PRT_NUM,
                    AKS_PRT_NUM,
                    UPC_CD,
                    IVCE_NUM,
                    IVCE_LNE_STAT,
                        IVCE_VRFN_IND,
                        ROW_NUMBER() OVER (
                            PARTITION BY
                                IVCE_HDR_ID,
                                UPPER(
                                    ISNULL(MFR_NM, '')
                                    + ISNULL(MFR_PRT_NUM, '')
                                    + ISNULL(ITM_LDSC, '')
                                )
                            ORDER BY IVCE_DTL_UID
                        ) AS rn
                FROM RPAO.IVCE_DTL WITH (NOLOCK)
                WHERE IVCE_HDR_ID = ?
            )
            SELECT *
            FROM DistinctDesc
            WHERE rn = 1;
        """
        invoice_details_df = get_db_records_as_df(
            Azure_server, Azure_database,
            Azure_username, Azure_password, temp_sql_query,(hdr_id,)
        )

    if len(invoice_details_df) >0:
        list_of_aks = []
        list_of_upc = []
 
        for _, row in invoice_details_df.iterrows():

            apn, upc = normalize_identifiers(
            row.get("AKS_PRT_NUM"),
            row.get("UPC_CD"),
            row.get("VNDR_PRT_NUM")
        )
 
            if apn and str(apn).upper() != "NULL":
                list_of_aks.append(apn)
    
            if upc and str(upc).upper() != "NULL":
                list_of_upc.append(upc)

        list_of_mpn = [
            item for item in invoice_details_df['MFR_PRT_NUM'].dropna()
            if str(item).upper() != 'NULL'
        ]
        list_of_mfr = [
            item for item in invoice_details_df['MFR_NM'].dropna()
            if str(item).upper() != 'NULL'
        ]
        list_of_desc = [
            item for item in invoice_details_df['ITM_LDSC'].dropna()
            if str(item).upper() != 'NULL'
        ]
    
        mdm_item_master_df = get_aiml_trainable_table_data(input_details,
                                                      list_of_aks,list_of_upc,list_of_mpn)
        clean_mfg_df = pd.DataFrame()
        clean_mfg_for_pomfr_df = pd.DataFrame()

        po_manufacturer = ""
        is_mfg_query_executed = False
        is_po_query_executed = False
        is_po_mfg_query_executed = False
        error_message = ""

        step_name = ""

        for dtl_index, row in invoice_details_df.iterrows():
            is_identified_from_lot = False
            is_ai_call_needed = True
            step_name = ""
            processed_status = False



            dtl_start_time = time.perf_counter()
            ivce_num = str(row['IVCE_NUM'])

            input_details['DTL_ID'] = str(row['IVCE_DTL_UID'])
            item_desc = str(row['ITM_LDSC'])

            match_key = ((row['MFR_NM'] or '').strip() +
                        (row['MFR_PRT_NUM'] or '').strip() +
                        (row['ITM_LDSC'] or '').strip()).upper()

            match_key = re.sub(r'[^a-zA-Z0-9]', '', match_key).upper()
            if row['IVCE_LNE_STAT'] is None: #or str(row['IVCE_LNE_STAT']) == 'NULL'
                processed_status = identify_processed_status(match_key,ivce_num , hdr_id)
            try:
                clean_manufacturer = ""
                if str(processed_status).lower() != "false":
                    pass

                elif str(item_desc).upper() == "FEE" or str(item_desc).upper() == "TAX":
                    clean_manufacturer = str(item_desc).upper()
                    is_ai_call_needed = False
                    step_name = "NM"
                elif (
                    str(item_desc).upper() == "FREIGHT"
                    or str(item_desc).upper() == "FREIGHT - LINE ITEM"
                ):
                    clean_manufacturer = "FREIGHT"
                    is_ai_call_needed = False
                    step_name = "NM"
                elif str(item_desc).upper() == "ADJUSTMENTS":
                    clean_manufacturer = "AP ADJUSTMENT"
                    is_ai_call_needed = False
                    step_name = "NM"
                else:
                    clean_manufacturer = identify_discount_item(str(item_desc))
                    if clean_manufacturer == "":
                        (
                            clean_manufacturer,
                            clean_mfg_df,
                            clean_mfg_for_pomfr_df,
                            po_manufacturer,
                            is_mfg_query_executed,
                            is_po_query_executed,
                            is_po_mfg_query_executed,
                            is_ai_call_needed,
                            step_name,
                            is_identified_from_lot
                        )= get_clean_manufacturer(
                            input_details,
                            row,
                            mdm_item_master_df,
                            list_of_mfr,
                            list_of_desc,
                            po_num,
                            clean_mfg_df,
                            clean_mfg_for_pomfr_df,
                            po_manufacturer,
                            is_mfg_query_executed,
                            is_po_query_executed,
                            is_po_mfg_query_executed,
                            is_rental
                        )
                    else:
                        is_ai_call_needed = False
                        step_name = "NM"

                is_ai_call_needed,temp_duplicate_dtl_ids = update_trkg_and_dtl(
                    clean_manufacturer,
                    is_ai_call_needed,
                    step_name,
                    processed_status,
                    is_identified_from_lot,
                    match_key,ivce_num,hdr_id
                )
                if is_ai_call_needed:
                    list_detail_id.append(str(row['IVCE_DTL_UID']))
                    duplicate_dtl_ids.append(temp_duplicate_dtl_ids)

            except Exception as e:
                tb = traceback.format_exc()
                error_message += f"DTL ID:- {str(row['IVCE_DTL_UID'])} - Error Message:- {e}"
                error_flag = True
            end_time = time.perf_counter()
            write_tracing_logs(['Status','DTL_ID','StartTime','EndTime','ExecutionTime(s)'],
                    [
                        'FAILED' if error_flag else 'SUCCESS',
                        input_details['DTL_ID'],
                        dtl_start_time,
                        end_time,
                        round(end_time - dtl_start_time, 3)
                    ],
                    input_details['PerfomanceTest_DTL_LOG'])


        api_response = {}
        if not bulk_ai_call :
            if list_detail_id:
                is_has_detail_ids = True
                ai_detail_id_list = ai_detail_id_list + list_detail_id
                try:
                    uuid_val = str(uuid.uuid4())
                    api_response = call_ai_api(list_detail_id,uuid_val)
                    if api_response["Status"] == "FAILED":
                        error_message = api_response["StepFailed"]
                    status = api_response["Status"]
                except Exception as e:
                    tb = traceback.format_exc()
                    api_response= {
                                "Response":str(e)+str(tb),
                                "Status": "FAILED",
                                "DetailsIdList": list_detail_id,
                                "ID": "null"
                            }
                    status = "FAILED"
                    error_message = "Overall API failed"

                temp1_duplicate_dtl_ids = flatten_list_of_lists_safe(duplicate_dtl_ids)
                apply_ai_api_invoice_dtl_status(api_response, temp1_duplicate_dtl_ids)

            else:
                is_has_detail_ids = False
        else:
            if list_detail_id:
                is_has_detail_ids = True
                ai_detail_id_list = ai_detail_id_list + list_detail_id
            else:
                is_has_detail_ids = False

        write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
                         [
                            "Process Completed for : "+str(hdr_id),
                            "","","","","","","","","","","",""
                        ],
                         input_details['DetailLogFileName'])
        status = "COMPLETED"

    else:
        write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
                         [
                            "Process Done No Records for"+str(hdr_id),
                            "","","","","","","","","","","",""
                        ],
                         input_details['DetailLogFileName'])
        status = "NORECORDS"


    if error_flag:
        status = "FAILED"


    end_time = time.perf_counter()
    write_tracing_logs(['Status','HDR_ID','DTL_COUNT','StartTime','EndTime','ExecutionTime(s)'],
                    [
                        status,
                        hdr_id,
                        str(len(invoice_details_df)),
                        hdr_start_time,end_time,
                        round(end_time - hdr_start_time, 3)
                    ],
                    input_details['PerfomanceTest_HDR_LOG'])

    output_details = {}
    output_details['FileName'] = input_details['DetailLogFileName']
    output_details['Status'] = status
    output_details['ErrorMessage'] = error_message
    output_details["Comment"] = api_response

    return (output_details,
            ai_detail_id_list,
            is_has_detail_ids,
            str(list_detail_id),
            str(duplicate_dtl_ids))


def bulk_update_queue_status(status_value, comment, queue_ids):
    comment = str(comment).replace("'",'"')
    status_value = status_value.upper()

    temp_sql_query = f"""
            UPDATE RPAO.SPND_RPT_MSTR WITH (ROWLOCK)
            SET REC_STAT_VAL = '{status_value}',
                SPND_RPT_MSTR_NT = '{comment}',
                REC_UPDD_BY_ID = 'PY-SRDC',
                REC_UPDD_DTTM = GETDATE()
            WHERE
                SPND_RPT_UID IN ({queue_ids});
            """ # nosec
    temp_dbx_query = f"""
        UPDATE {dbrx_sdp_catalog_name}.rpao_silver.spnd_rpt_mstr
        SET
            REC_STAT_VAL = '{status_value}',
            SPND_RPT_MSTR_NT = '{comment}',
            REC_UPDD_BY_ID = 'PY-SRDC',
            REC_UPDD_DTTM = current_timestamp()
        WHERE
            SPND_RPT_UID IN ({queue_ids})
        """

    

    time.sleep(0.1)
    set_db_records(Azure_server, Azure_database, Azure_username, Azure_password, temp_sql_query)
    execute_dbx_query(dbrx_sdp_host,dbrx_sdp_token,dbrx_sdp_http_path,dbrx_sdp_warehouseid,temp_dbx_query)
    

    return status_value


def update_queue_status(status_value, comment, queue_id,retry_count,error_message,max_retry_count):
    error_message = str(error_message).replace("'",'"')[:999]
    comment = str(comment).replace("'",'"')
    status_value = status_value.upper()

    if  "FAILED" in status_value or status_value == "ERROR":
        retry_count += 1
        if retry_count<int(max_retry_count):
            status_value = "RETRIED"

    if status_value.upper() == "INPROGRESS":
        temp_sql_query = """
                            UPDATE RPAO.SPND_RPT_MSTR WITH (ROWLOCK)
                                            SET REC_STAT_VAL = ?,
                                                REC_UPDD_BY_ID = 'PY-SRDC',
                                                REC_UPDD_DTTM = GETDATE()
                                            WHERE
                                                SPND_RPT_UID = ?;
                        """
        
        temp_dbx_query = f"""
                UPDATE {dbrx_sdp_catalog_name}.rpao_silver.spnd_rpt_mstr
                SET
                    REC_STAT_VAL = ?,
                    REC_UPDD_BY_ID = 'PY-SRDC',
                    REC_UPDD_DTTM = current_timestamp()
                WHERE
                    SPND_RPT_UID = ?
                """

        params = (status_value,queue_id)
    else:
        temp_sql_query = """
                                            UPDATE RPAO.SPND_RPT_MSTR WITH (ROWLOCK)
                                            SET REC_STAT_VAL = ?,
                                                SPND_RPT_MSTR_NT = ?,
                                                REC_UPDD_BY_ID = 'PY-SRDC',
                                                REC_UPDD_DTTM = GETDATE(),
                                                RTRY_CNT = ? ,
                                                ERR_MSG_SDSC = ?
                                            WHERE
                                                SPND_RPT_UID = ?;
                                    """
        
        temp_dbx_query = f"""
                                            UPDATE {dbrx_sdp_catalog_name}.rpao_silver.spnd_rpt_mstr
                                            SET
                                                REC_STAT_VAL = ?,
                                                SPND_RPT_MSTR_NT = ?,
                                                REC_UPDD_BY_ID = 'PY-SRDC',
                                                REC_UPDD_DTTM = current_timestamp(),
                                                RTRY_CNT = ?,
                                                ERR_MSG_SDSC = ?
                                            WHERE
                                                SPND_RPT_UID = ?
                                            """

        params = (status_value,comment,retry_count,error_message,queue_id)
    time.sleep(0.1)
    set_db_records(Azure_server, Azure_database, Azure_username,
                   Azure_password, temp_sql_query,params)
    execute_dbx_query(dbrx_sdp_host,dbrx_sdp_token,dbrx_sdp_http_path,dbrx_sdp_warehouseid,temp_dbx_query,params)

    return status_value

def create_new_queue(
    header_id,
    po_number,
    source_value,
    is_rental,
    retry_count,
    server_detail,
    queue_status
):
    server_detail = str(server_detail).replace("'",'"')
    retry_count += 1
    temp_sql_query = """
                            INSERT INTO [RPAO].[SPND_RPT_MSTR] WITH (ROWLOCK) (
                                IVCE_HDR_ID,
                                PRCH_ORDR_NUM,
                                SRC_NM,
                                IS_RNTL_FLG,
                                REC_STAT_VAL,
                                RTRY_CNT,
                                REC_CRTD_DTTM,
                                REC_CRTD_BY_ID,
                                REC_UPDD_DTTM,
                                REC_UPDD_BY_ID,
                                SPND_RPT_MSTR_NT)
                            VALUES (
                                ?,
                                ?,
                                ?,
                                ?,
                                ?,
                                ?,
                                GETDATE(),
                                'PY-SRDC',
                                GETDATE(),
                                'PY-SRDC',
                                ?
                            );
                    """
    temp_dbx_query = f"""
                        INSERT INTO {dbrx_sdp_catalog_name}.rpao_silver.spnd_rpt_mstr (
                            IVCE_HDR_ID,
                            PRCH_ORDR_NUM,
                            SRC_NM,
                            IS_RNTL_FLG,
                            REC_STAT_VAL,
                            RTRY_CNT,
                            REC_CRTD_DTTM,
                            REC_CRTD_BY_ID,
                            REC_UPDD_DTTM,
                            REC_UPDD_BY_ID,
                            SPND_RPT_MSTR_NT
                        )
                        VALUES (
                            ?,
                            ?,
                            ?,
                            ?,
                            ?,
                            ?,
                            current_timestamp(),
                            'PY-SRDC',
                            current_timestamp(),
                            'PY-SRDC',
                            ?
                        )
                        """

    params = (header_id,po_number,source_value,is_rental,queue_status,retry_count,server_detail)
    set_db_records(Azure_server, Azure_database, Azure_username,
                   Azure_password, temp_sql_query,params)
    execute_dbx_query(dbrx_sdp_host,dbrx_sdp_token,dbrx_sdp_http_path,dbrx_sdp_warehouseid,temp_dbx_query,params)

def process_queue_items(env,top_count,max_retry_count,source_value,queue_status,server_detail):
    initialize_variable(env)
    bulk_ai_call = True
    id_details_map = {}
    dupl_id_details_map = {}
    api_status_list = {}
    new_uuid = str(uuid.uuid4())

    ai_detail_id_list = []
    input_details = {
        "DetailLogFileName":f"DetailLog_{datetime.now().strftime('%Y-%m-%d-%H')}",
        "ProcessingLogTimeFileName": f"PROCESSINGLOGTime_"
                                        f"{datetime.now().strftime('%Y-%m-%d-%H')}",
        "PerfomanceTest_DTL_LOG": f"PerfomanceTest_DTL_LOG_"
                                        f"{datetime.now().strftime('%Y-%m-%d-%H')}",
        "PerfomanceTest_HDR_LOG": f"PerfomanceTest_HDR_LOG_"
                                        f"{datetime.now().strftime('%Y-%m-%d-%H')}"
    }
    error_flag = "COMPLETED"
    output_details ={
                "ErrorMessage": ""
            }

    temp_sql_query = f"""
            SELECT
                TOP({top_count})
                SPND_RPT_UID,
                IVCE_HDR_ID,
                PRCH_ORDR_NUM,
                SRC_NM,
                IS_RNTL_FLG,
                RTRY_CNT,
                CASE
                    WHEN SPND_RPT_MSTR_NT LIKE '%"ID":%'
                    THEN SUBSTRING(
                            SPND_RPT_MSTR_NT,
                            CHARINDEX('"ID": "', SPND_RPT_MSTR_NT) + 7,
                            CHARINDEX(
                                '"',
                                SPND_RPT_MSTR_NT,
                                CHARINDEX('"ID": "', SPND_RPT_MSTR_NT) + 7
                            ) - (CHARINDEX('"ID": "', SPND_RPT_MSTR_NT) + 7)
                        )
                    ELSE ''
                END AS ID
            FROM
                RPAO.SPND_RPT_MSTR WITH (NOLOCK)
            WHERE
                (
                    REC_STAT_VAL LIKE '{queue_status}'
                    OR
                    (
                        REC_STAT_VAL = 'AI-PENDING'
                        AND REC_UPDD_DTTM < DATEADD(HOUR, -4, GETDATE())
                    )
                    OR
                    (
                        REC_STAT_VAL = 'INPROGRESS'
                        AND REC_UPDD_DTTM < DATEADD(HOUR, -4, GETDATE())
                    )
                )
                AND REC_STAT_VAL != 'COMPLETED'
                AND (SRC_NM = '{source_value}' OR SRC_NM = '{source_value}-RETRIED')
                AND SPND_RPT_MSTR_NT LIKE '{server_detail}%'
            ORDER BY SPND_RPT_UID
            """ #nosec

    queue_details_df = get_db_records_as_df(
        Azure_server,
        Azure_database,
        Azure_username,
        Azure_password,
        temp_sql_query
    )

    if len(queue_details_df) > 0:
        queue_details_df['IVCE_HDR_ID'] = queue_details_df['IVCE_HDR_ID'].astype(str)
        queue_details_df = queue_details_df.sort_values(by='SPND_RPT_UID')
        queue_details_df = queue_details_df.drop_duplicates(
            subset=['IVCE_HDR_ID'],
            keep='first'
        ).reset_index(drop=True)

        lst_header_id = [item for item in queue_details_df['IVCE_HDR_ID'].dropna()]
        lst_queue_ids = [item for item in queue_details_df['SPND_RPT_UID'].dropna()]
        formatted_header_ids = ', '.join(f"'{item}'" for item in lst_header_id)
        temp_sql_query = f"""
                WITH DistinctDesc AS (
                SELECT
                        IVCE_HDR_ID,
                        IVCE_DTL_UID,
                        ITM_LDSC,
                        MFR_NM,
                        MFR_PRT_NUM,
                        VNDR_PRT_NUM,
                        AKS_PRT_NUM,
                        UPC_CD,
                        IVCE_NUM,
                        IVCE_LNE_STAT,
                        IVCE_VRFN_IND,
                        ROW_NUMBER() OVER (
                            PARTITION BY
                                IVCE_HDR_ID,
                                {sql_exp_matchkey}
                            ORDER BY IVCE_DTL_UID
                        ) AS rn
                    FROM RPAO.IVCE_DTL WITH (NOLOCK)
                    WHERE IVCE_HDR_ID IN ({formatted_header_ids})
                )
                SELECT *
                FROM DistinctDesc
                WHERE rn = 1;
                            """ # nosec
        invoice_details_df = get_db_records_as_df(
            Azure_server,
            Azure_database,
            Azure_username,
            Azure_password,
            temp_sql_query
        )
        if len(invoice_details_df) >0:
            status_response = {}
            list_of_queues = []
            api_response = {}
            for queue_index, row in queue_details_df.iterrows():
                queue_id = str(row['SPND_RPT_UID'])
                update_queue_status("INPROGRESS",str(server_detail)+"",queue_id,1,"",3)
                is_has_detail_ids = False
                try:
                    exists_uuid = str(row['ID'])
                    if str(exists_uuid) == "":
                        exists_uuid = new_uuid
                    header_id = str(row['IVCE_HDR_ID'])
                    invoice_details_df['IVCE_HDR_ID'] = (
                        invoice_details_df['IVCE_HDR_ID'].astype(str))
                    temp_invoice_details_df = invoice_details_df[(
                        invoice_details_df['IVCE_HDR_ID'] == str(header_id))
                    ]
                    po_number = str(row['PRCH_ORDR_NUM'])
                    is_rental = str(row['IS_RNTL_FLG'])
                    source_value = str(row['SRC_NM'])
                    queue_id = str(row['SPND_RPT_UID'])

                    retry_count = int(row['RTRY_CNT'])
                    input_details["HeaderID"] = header_id
                    input_details["PoNumber"] = po_number

                    (
                        status_response,
                        ai_detail_id_list,
                        is_has_detail_ids,
                        detail_id_list,
                        duplicate_dtl_ids
                    ) = clean_up_engine(
                        header_id,
                        po_number,
                        env,
                        is_rental,
                        source_value,
                        temp_invoice_details_df,
                        input_details,
                        ai_detail_id_list,
                        bulk_ai_call
                    )
                    if is_has_detail_ids:
                        duplicate_dtl_ids = ast.literal_eval(duplicate_dtl_ids)
                        detail_id_list = ast.literal_eval(detail_id_list)
                        duplicate_dtl_ids = dedupe_preserve_order(
                            flatten_list_of_lists_safe(duplicate_dtl_ids)
                        )
                        detail_id_list = dedupe_preserve_order(
                            flatten_list_of_lists_safe(detail_id_list)
                        )

                        if exists_uuid in id_details_map:
                            id_details_map[exists_uuid].extend(detail_id_list)
                            dupl_id_details_map[exists_uuid].extend(duplicate_dtl_ids)
                        else:
                            id_details_map[exists_uuid] = detail_id_list
                            dupl_id_details_map[exists_uuid] = duplicate_dtl_ids
                except Exception as e:
                    error_flag = "ERROR"
                    tb = traceback.format_exc()
                    status_response["Comment"] = ""
                    status_response['FileName'] = input_details['DetailLogFileName']
                    status_response["Status"] = "ERROR"
                    status_response["ErrorMessage"] = str(e)+" | traceback : "+str(tb)

                if(
                    status_response["Status"].upper() == "COMPLETED"
                    and is_has_detail_ids
                    and bulk_ai_call
                ):
                    update_queue_status(
                        "AI-PENDING",
                        str(server_detail)+ " - "+ str(status_response["Comment"]),
                        queue_id,
                        retry_count,
                        status_response["ErrorMessage"],
                        max_retry_count
                    )
                    queue_updates = {
                                        "Status": status_response["Status"],
                                        "Comment":  status_response["Comment"],
                                        "QueueID": queue_id,
                                        "RetryCount": retry_count,
                                        "ErrorMessage":status_response["ErrorMessage"],
                                        "ID": exists_uuid,
                                        "Header_ID": header_id,
                                        "PO_NUM": po_number,
                                        "IsRental": is_rental
                                    }
                    list_of_queues.append(queue_updates)
                else:
                    status_response["Status"] = update_queue_status(
                        status_response["Status"],
                        str(server_detail)+ " - "+str(status_response["Comment"]),
                        queue_id,
                        retry_count,
                        status_response["ErrorMessage"],
                        max_retry_count
                    )

                    if status_response["Status"] == "RETRIED":
                        temp_source_value = source_value
                        if status_response["Status"] not in source_value:
                            temp_source_value = source_value+"-"+status_response["Status"]
                        create_new_queue(header_id,po_number,temp_source_value,is_rental,retry_count,server_detail,"NEW")

                    error_flag = status_response["Status"]
                    if status_response["Status"] != "COMPLETED":
                        output_details['ErrorMessage'] += (
                            f", {header_id}-{status_response['Status']}")


            if bulk_ai_call and len(ai_detail_id_list) >0:
                for uuid_val, detail_list in id_details_map.items():
                    detail_list = dedupe_preserve_order(detail_list)
                    duplicate_detail_list = dedupe_preserve_order(
                        flatten_list_of_lists_safe(dupl_id_details_map.get(uuid_val, []))
                    )
                    try:
                        api_response = call_ai_api(detail_list,uuid_val)
                        #print("Sending to AI-API")
                    except Exception as e:
                        tb = traceback.format_exc()
                        api_response={
                                    "Response":str(e)+str(tb),
                                    "Status": "FAILED",
                                    "DetailsIdList": detail_list,
                                    "ID": uuid_val,
                                    "StepFailed": "API Call Failed"
                                }
                    api_status_list[uuid_val] = api_response
                    apply_ai_api_invoice_dtl_status(
                        api_response,
                        duplicate_detail_list,
                    )
            else:
                print("Bulk AI Call: "+str(bulk_ai_call)+" | Detail List: "+str(ai_detail_id_list))

            if list_of_queues:

                vflag = False
                for each_queue in list_of_queues:
                    v_status = "AI"+str(api_status_list[each_queue['ID']]["Status"])
                    try:
                        if str(v_status) == "AISUCCESS":
                            v_status = "COMPLETED"
                        else:
                            each_queue['ErrorMessage'] = (
                                str(api_status_list[each_queue['ID']]["Response"])
                            )
                        status_response["Status"] = update_queue_status(
                            v_status,
                            (
                                str(server_detail)+ " - "+
                                str(each_queue['Comment'])+", "+
                                str(api_status_list[each_queue['ID']])
                            ),
                            each_queue['QueueID'],
                            each_queue['RetryCount'],
                            each_queue['ErrorMessage'],
                            max_retry_count
                        )

                        if str(status_response["Status"]) == "RETRIED":
                            temp_source_value =str(source_value)
                            if status_response["Status"] not in temp_source_value:
                                temp_source_value =(
                                    str(source_value)+"-"+str(status_response["Status"]))
                            create_new_queue(
                                each_queue['Header_ID'],
                                each_queue['PO_NUM'],
                                temp_source_value,
                                each_queue['IsRental'],
                                each_queue['RetryCount'],
                                str(server_detail)+ " - "+str(api_status_list[each_queue['ID']]),
                                "NEW"
                            )

                        if str(status_response["Status"]) == "AISUCCESS":
                            status_response["Status"] = "COMPLETED"
                        error_flag = str(status_response["Status"])
                        if str(status_response["Status"]) != "COMPLETED":
                            output_details['ErrorMessage'] +=(
                                f", {each_queue['Header_ID']}-{status_response['Status']}"
                            )

                    except Exception as e:
                        if not vflag:
                            vflag = True
                            tb = traceback.format_exc()
                            notify_ms_teams(
                                "ERROR - URGENT",
                                str(e)+", "+str(tb),
                                "404",
                                DBEnvironment,
                                (
                                    "ListOfQueues : "+str(list_of_queues)+
                                    ", API_Response : "+
                                    str(api_status_list[each_queue['ID']]).replace("'",'"')
                                ),
                                'SRDC',
                                "True"
                            )
            else:
                print("queue items not needed to update...")

        else:
            output_details['ErrorMessage'] = f"NoRecords at any header id ({formatted_header_ids})"
            error_flag = "NORECORDS"
            lst_queue_ids = ', '.join(f"'{item}'" for item in lst_queue_ids)
            bulk_update_queue_status(error_flag,str(server_detail)+str(error_flag),lst_queue_ids)
    else:
        output_details['ErrorMessage'] = (
            f"NoRecords In Queues (REC_STAT_VAL like '{queue_status}' "
            f"and (SRC_NM = '{source_value}' or SRC_NM = '{source_value}-RETRIED'))"
        )
        error_flag = "NORECORDS"


    output_details['FileName'] = input_details['DetailLogFileName']
    output_details['Status'] = error_flag
    json_response = {
        "Status":error_flag,
        "NotifySupportTeam": "True",
        "ErrorCode":"200",
        "ErrorMessage": str(output_details['ErrorMessage']),
        "AdditionalDetails": "FileName:- "+str(input_details['DetailLogFileName'])
    }
    return json_response


def identify_processed_status(match_keyword, invoice_number, hdr_id):
    temp_sql_query = f"""
            SELECT
                IVCE_DTL_UID,
                CLN_MFR_AI_NM,
                CLN_MFR_PRT_NUM,
                CLN_AKS_PRT_NUM,
                CLN_UPC_NUM,
                CLN_UNSPSC_CD,
                CLN_DESC_LDSC,
                IVCE_LNE_STAT,
                IVCE_VRFN_IND,
                RNTL_IND,
                CTGY_ID
            FROM
                RPAO.IVCE_DTL WITH (NOLOCK)
            WHERE
                {sql_exp_matchkey} = UPPER(
                            REPLACE( ?, ' ', '')
                                        )
                AND IVCE_NUM = ?
                AND IVCE_LNE_STAT IS NOT NULL
                AND IVCE_LNE_STAT != ''
                AND IVCE_HDR_ID !=  ?
                ORDER BY IVCE_DTL_UID DESC
            """

    processed_records_df = get_db_records_as_df(
        Azure_server,
        Azure_database,
        Azure_username,
        Azure_password,
        temp_sql_query,
        (match_keyword,invoice_number,hdr_id)
    )

    if len(processed_records_df) > 0:
        parent_dtl_id = str(processed_records_df.loc[processed_records_df.index[0], 'IVCE_DTL_UID'])
        parent_stat = str(processed_records_df.loc[processed_records_df.index[0], 'IVCE_LNE_STAT'])
        write_tracing_logs(
            ['MatchKey', 'InvoiceNum', 'HdrId', 'Result', 'ParentDTLID', 'ParentStat', 'RowCount'],
            [match_keyword, invoice_number, hdr_id, 'FOUND', parent_dtl_id, parent_stat,
             len(processed_records_df)],
            "PreProcessedLog_" + datetime.now().strftime("%Y-%m-%d-%H")
        )
        return processed_records_df
    write_tracing_logs(
        ['MatchKey', 'InvoiceNum', 'HdrId', 'Result', 'ParentDTLID', 'ParentStat', 'RowCount'],
        [match_keyword, invoice_number, hdr_id, 'NOT_FOUND', '', '', 0],
        "PreProcessedLog_" + datetime.now().strftime("%Y-%m-%d-%H")
    )
    return False

def populate_queues(env,src_val,server_details,top_count,queue_status):
    initialize_variable(env)
    temp_sql_query = f"""
            SELECT DISTINCT Top({top_count})
                H.IVCE_HDR_UID,
                H.PRCH_ORDR_NUM,
                IS_RNTL_FLG = CASE
                    WHEN H.RNTL_IND = 'Y' THEN 'Y'
                    ELSE 'N'
                END
            FROM
                [RPAO].[IVCE_HDR] H WITH(NOLOCK)
            INNER JOIN
                [RPAO].[IVCE_DTL] D WITH(NOLOCK)
                ON H.IVCE_HDR_UID = D.IVCE_HDR_ID
            WHERE
                H.IVCE_INRS_PST_STAT = 'Y'
                AND (D.[CLN_MFR_AI_NM] = 'NULL' OR D.[CLN_MFR_AI_NM] IS NULL)
                AND D.IVCE_LNE_STAT IS NULL
                AND NOT EXISTS (
                    SELECT 1
                    FROM [RPAO].[SPND_RPT_MSTR] S WITH(NOLOCK)
                    WHERE
                        S.IVCE_HDR_ID = H.IVCE_HDR_UID
                        AND S.REC_UPDD_BY_ID = 'PY-SRDC'
                )
                AND Convert(Date, H.REC_CRTD_DTTM ) >= '2025-01-01'
            ORDER BY IVCE_HDR_UID
    """ # nosec

    new_records_df = get_db_records_as_df(
        Azure_server,
        Azure_database,
        Azure_username,
        Azure_password,
        temp_sql_query
    )
    new_records_df = new_records_df.drop_duplicates(subset=['IVCE_HDR_UID'], keep='first')
    if len(new_records_df) > 0:
        for new_rec_index, row in new_records_df.iterrows():
            create_new_queue(
                str(row['IVCE_HDR_UID']),
                str(row['PRCH_ORDR_NUM']),
                src_val,
                str(row['IS_RNTL_FLG']),
                0,
                server_details,
                queue_status
            )
