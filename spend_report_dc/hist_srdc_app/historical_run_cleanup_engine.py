import os
import re
import time
import traceback
import uuid
from datetime import datetime

import pandas as pd
import requests
from azure.identity import ClientSecretCredential
from azure.keyvault.secrets import SecretClient
from dotenv import load_dotenv
from spend_report_dc.config import Config

from .library_functions import (
    df_to_dict,
    get_db_records_as_df,
    notify_ms_teams,
    set_db_records,
    write_tracing_logs,
)

load_dotenv()

def call_ai_api(detail_ids,new_id):
    response={
        "Response":"",
        "Status":"",
        "DetailsIdList":"",
        "ID":"",
        "StepFailed":""
    }
    if DBEnvironment == "DEV":
        client_id = Config.AZURE_DATABASE_DEV_CLIENT_ID
        client_secret = Config.AZURE_DATABASE_DEV_CLIENT_SECRET
        scope= Config.AZURE_DATABASE_DEV_SCOPE
        tenant_id = Config.AZURE_DATABASE_DEV_TENANT_ID
        api_url = Config.AZURE_DATABASE_DEV_API_URL
        token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
    elif DBEnvironment == "PROD":
        client_id = Config.AZURE_DATABASE_PROD_CLIENT_ID
        client_secret = Config.AZURE_DATABASE_PROD_CLIENT_SECRET
        scope= Config.AZURE_DATABASE_PROD_SCOPE
        tenant_id = Config.AZURE_DATABASE_PROD_TENANT_ID
        api_url = Config.AZURE_DATABASE_PROD_API_URL
        token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"


    payload = {
        "id": str(new_id),
        "invoice_detail_ids": detail_ids,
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
                        "DetailsIdList": detail_ids,
                        "ID": new_id,
                        "StepFailed": "TokenFailed"
                    }
            notify_ms_teams("ERROR - IMP!",response,'404',DBEnvironment,
                            "Failed while trying to get the token for AI API endpoint","SRDC",
                            "True")
            return response
        else:
            break

    access_token = token_response.json().get("access_token")

    # Step 2: Call your API with the Bearer token
    api_headers = {
        'Content-Type': 'application/json',
        'Authorization': f"Bearer {access_token}"
    }
    print("API CALL For : "+str(payload))

    api_response = requests.post(api_url, headers=api_headers,
                                 json=payload, timeout=Config.TIME_OUT_TIME)

    if api_response.status_code != 200:
        response={
                    "Response":api_response,
                    "Status": "FAILED",
                    "DetailsIdList": detail_ids,
                    "ID": new_id,
                    "StepFailed": "API Call Failed"
                }

        notify_ms_teams("ERROR - IMP!",response,'404',DBEnvironment,
                        "Failed while calling the AI API endpoint","SRDC","True")
    else:
        print("Successfully posted to AI")
        response={
                    "Response":api_response,
                    "Status": "SUCCESS",
                    "DetailsIdList": detail_ids,
                    "ID": new_id,
                    "StepFailed": "null"
                }
    return response

def get_description_list_as_dict():
    vtemp_df = pd.read_excel(r'Input/Uncleaned_Description_Mapping.xlsx',
                             sheet_name='DescriptionList', usecols=[0, 1])

    vtemp_df.dropna(inplace=True)

    vtemp_df.iloc[:, 0] = vtemp_df.iloc[:, 0].astype(str)
    vtemp_df['Key_Length'] = vtemp_df.iloc[:, 0].apply(len)
    global gbl_DiscList_df

    gbl_DiscList_df = vtemp_df.sort_values(by='Key_Length',
                                           ascending=False).drop(columns=['Key_Length'])

def initialize_variable(environment):
    today_date = datetime.now().strftime("%Y-%m-%d")
    log_directory = fr"C:\\SPND_RPT_PRCS_AI\\{environment}\\{today_date}"
    os.makedirs(log_directory, exist_ok=True)



    key_vault_name = "AKS-KV-RPA-PA-"+str(environment).upper()
    key_vault_uri  = f"https://{key_vault_name}.vault.azure.net/"


    credential = ClientSecretCredential(
        tenant_id= Config.AZURE_TENANT_ID,
        client_id= Config.AZURE_CLIENT_ID,
        client_secret = Config.AZURE_CLIENT_SECRET_AI
    )
    client = SecretClient(vault_url=key_vault_uri , credential=credential)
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

    secret_name = Config.INRS_DATABASE_SECRET
    cred = get_secret(secret_name)

    INRS_database = str(cred.properties.content_type).split('|')[2]
    INRS_server = str(cred.properties.content_type).split('|')[0]
    INRS_username = str(cred.properties.content_type).split('|')[1]
    INRS_password = cred.value

    global gbl_DiscList_df
    gbl_DiscList_df = pd.DataFrame()

    global ExcludedCleanMFR
    ExcludedCleanMFR = ["GENERIC WIRE", "GENERIC - OTHER", "GENERIC CONDUIT",
                        "GENERIC CONDUIT FITTINGS", "GENERIC CONDUIT/CONDUIT FITTINGS",
                        "GENERIC LIGHTING", "LOT"]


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

def get_clean_manufacturer_from_mdm(input_details,in_apn,in_upc, in_source_df):
    matched_record = []
    source_match = ""
    in_upc = validate_upc(in_upc)


    if str(in_apn).upper() != "NULL" and in_apn is not None:
        matched_record = in_source_df[(in_source_df['APN'].str.strip() == in_apn)]
        source_match = "APN"

    if len(matched_record) <1 and str(in_upc).upper() != "NULL" and in_upc is not None :
        # matched_record = in_source_df[(in_source_df['UPC'].str.strip()
        # == normalize_upc_1(trim_leading_zeros(in_upc)))]
        matched_record = in_source_df[(in_source_df['UPC'].str.strip() == in_upc)]
        source_match = "UPC"
        # if len(matched_record) <1:
        #     matched_record = in_source_df[(in_source_df['UPC'].str.strip() == in_upc)]
        #     source_match = "UPC"

    out_cleanmanufacturer = None
    stepname = ""
    if len(matched_record)>0:
        stepname = source_match

        out_cleanmanufacturer = matched_record.loc[matched_record.index[0]]
        log_data = str(df_to_dict(matched_record,['APN','UPC'])).replace(',','|')
        write_tracing_logs(['Status','DTL_ID','APN','UPC','MFR','DESC','MatchedFrom',
                          'CLN_MFR','REF1','REF2','REF3'],
                         ['Matched',input_details['DTL_ID'],in_apn,in_upc,"","",source_match,
                          str(out_cleanmanufacturer),"MappingData - "+str(log_data),"",""],
                         input_details['DetailLogFileName'])
    else:
        log_data = str(df_to_dict(in_source_df,['APN', 'UPC'])).replace(',','|')
        write_tracing_logs(['Status','DTL_ID','APN','UPC', 'MFR','DESC','MatchedFrom',
                          'CLN_MFR','REF1','REF2','REF3'],
                         ['NotMatched',input_details['DTL_ID'],in_apn,in_upc,"","","Step 1-3",
                          str(out_cleanmanufacturer),"MappingData - "+str(log_data),"",""],
                         input_details['DetailLogFileName'])

    return out_cleanmanufacturer, stepname

def get_clean_mfg_data(in_list_mfr,in_list_of_desc):
    where_clause = "1=2"
    # ==============================================================================================
    if in_list_mfr:
        formatted_mfr = ', '.join(
            f"""'{str(re.sub(r'^[^a-zA-Z0-9]+', '', item)).replace("'","''")}'"""
            for item in in_list_mfr)
        where_clause = f"MFR_NM IN ({formatted_mfr}) OR CLN_MFR_NM IN ({formatted_mfr})"

    temp_sql_query = f"""
                        select
                            MFR_NM,
                            CLN_MFR_NM
                        from
                            RPAO.MFR_DTL WITH (NOLOCK)
                        WHERE {where_clause}
                    """ # nosec
    mfr_map_data_df = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                           Azure_password, temp_sql_query)

    mfr_map_data_df['IS_MFR'] = 'Y'

    out_cleanmfg_df = pd.read_excel(r'Input/Uncleaned_Description_Mapping.xlsx',
                                    sheet_name='DesciptionMatch')

    normalized_in_listofdesc = [str(desc).replace(" ", "").upper() for desc in in_list_of_desc]

    out_cleanmfg_df = out_cleanmfg_df[
                            (out_cleanmfg_df['MFR_NM'].str.replace(" ", "")
                             .str.upper().isin(normalized_in_listofdesc)) |
                            (out_cleanmfg_df['CLN_MFR_NM'].str.replace(" ", "")
                             .str.upper().isin(normalized_in_listofdesc))
                        ]

    out_cleanmfg_df['IS_MFR'] = 'N'

    out_cleanmfg_df = pd.concat([out_cleanmfg_df, mfr_map_data_df], ignore_index=True)

    out_cleanmfg_df['MFR_NM'] = out_cleanmfg_df['MFR_NM'].str.upper()
    out_cleanmfg_df['CLN_MFR_NM'] = out_cleanmfg_df['CLN_MFR_NM'].str.upper()
    out_cleanmfg_df['IS_MFR'] = out_cleanmfg_df['IS_MFR'].str.upper()

    return out_cleanmfg_df



def get_manufacturer_from_po(input_details,in_ponumber):
    temp_sql_query = """
        SELECT
            DISTINCT(Manufacturer) AS DISTCT_MFR
        FROM
            PoDetail PD  WITH (NOLOCK)
            JOIN PoMaster PM WITH (NOLOCK) ON PD.PoMasterId = PM.PoMasterId
        WHERE
            PM.PoNumber = ?
    """

    temp_po_data = get_db_records_as_df(INRS_server, INRS_database, INRS_username,
                                      INRS_password, temp_sql_query, (in_ponumber,))
    out_pomanufacturer = ""
    if (len(temp_po_data) == 1
        and str(temp_po_data.loc[temp_po_data.index[0], 'DISTCT_MFR']).upper() != "NULL"
        and str(temp_po_data.loc[temp_po_data.index[0], 'DISTCT_MFR']) != ""):
        out_pomanufacturer = str(temp_po_data.loc[temp_po_data.index[0], 'DISTCT_MFR'])
        log_data = str(df_to_dict(temp_po_data,['DISTCT_MFR'])).replace(',','|')
        write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom',
                          'CLN_MFR','REF1','REF2','REF3'],
                         ['Available',input_details['DTL_ID'],"","","","","","",
                          "POTable",out_pomanufacturer,"POTable - "+str(log_data),"",""],
                         input_details['DetailLogFileName'])

    else:
        log_data = str(df_to_dict(temp_po_data,['DISTCT_MFR'])).replace(',','|')
        write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom',
                          'CLN_MFR','REF1','REF2','REF3'],
                         ['NotAvailable',input_details['DTL_ID'],"","","","","","","POTable",
                          "","POTable - "+str(log_data),"",""],
                         input_details['DetailLogFileName'])

    return out_pomanufacturer



def get_clean_manufacturer_from_mgf(input_details,in_mfr,in_desc,in_source_df,is_rental):
    source_match = ""
    out_cleanmanufacturer = None
    """
        Step 4: Match Using Manufacturer Name within the Mapping table.

    """
    in_mfr = str(in_mfr).upper().replace(" ","")
    in_mfr = re.sub(r'^[^a-zA-Z0-9]+', '', in_mfr)

    in_desc = str(in_desc).upper().replace(" ","")

    matched_record = in_source_df[
        (in_source_df['CLN_MFR_NM'].str.strip().str.replace(" ","") == in_mfr)
        & (in_source_df['IS_MFR'].str.strip() == "Y")]

    if len(matched_record) < 1:
        matched_record = in_source_df[
            (in_source_df['MFR_NM'].str.strip().str.replace(" ","") == in_mfr)
            & (in_source_df['IS_MFR'].str.strip() == "Y")]
        source_match = input_details["Step"]+" MFR_NM"
    else:
        source_match = input_details["Step"]+" CLN_MFR_NM"

    """
        Step 5: Match Using Description within the Mapping table.
    """


    if len(matched_record) < 1 and str(in_desc).strip() != "":
        matched_record = in_source_df[
            (in_source_df['MFR_NM'].str.strip().str.replace(" ","") == in_desc)
            & (in_source_df['IS_MFR'].str.strip() == "N")]
        source_match = input_details["Step"]+" DESC_MTCH"
        # if str(is_rental).upper() == "Y":
            # Flag = True # if rental need to concatenate the clean manufacturer value.

    if len(matched_record) > 0 or out_cleanmanufacturer is not None:
        if out_cleanmanufacturer is None:
            out_cleanmanufacturer = matched_record.loc[matched_record.index[0], 'CLN_MFR_NM']
            # if Flag:
            #     out_cleanmanufacturer = "RENTAL - "+out_cleanmanufacturer

        log_data = str(df_to_dict(matched_record,['CLN_MFR_NM','MFR_NM','IS_MFR'])).replace(',','|')
        status = "Matched"
    else:
        log_data = str(df_to_dict(in_source_df,['CLN_MFR_NM','MFR_NM','IS_MFR'])).replace(',','|')
        status = "NotMatched"
    write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
                    [status,input_details['DTL_ID'],"","","","",in_mfr,in_desc,source_match,
                     out_cleanmanufacturer,"MappingData - "+str(log_data),"",""],
                    input_details['DetailLogFileName'])

    return out_cleanmanufacturer, source_match

def get_clean_mfr_from_disc_list(in_disclist_df,in_line_desc):
    for index, row in in_disclist_df.iterrows():
        if str(row[0]).lower() in in_line_desc.lower():
            return str(row[1])
    return ""


def get_clean_manufacturer(input_details,in_line_item_detail,in_mdm_itemmaster_df,
                         in_list_of_mfr,in_list_of_desc,in_ponumber,in_cleanmfg_df,
                         in_cleanmfg_for_pomfr_df,in_pomanufacturer,is_mfg_query_executed ,
                         is_po_query_executed ,ispomfg_query_executed ,is_rental):
    out_cleanmanufacturer = None
    is_ai_call_needed = False
    is_identified_from_lot = False
    if len(in_mdm_itemmaster_df) >0:
        """
            # Get Clean MFR based on part numbers with in thee MDM Item Master Table
            Step 1: Match Using Archkey Part Number.
            Step 2: Match Using UPC.
        """

        out_cleanmanufacturer, input_details["Step"] = get_clean_manufacturer_from_mdm(
            input_details,in_line_item_detail["AKS_PRT_NUM"],
            in_line_item_detail["UPC_CD"],in_mdm_itemmaster_df)

    if out_cleanmanufacturer is None  or str(out_cleanmanufacturer) == "":
        is_ai_call_needed = True
        """
            Step 4: Match Using MFR(Manufacturer) name within the Mapping table.
            Step 5: Match Using Description within the Mapping table.
        """
        input_details["Step"] = "Step 4-5"
        if len(in_cleanmfg_df) == 0 and not is_mfg_query_executed :
            is_mfg_query_executed  = True
            in_cleanmfg_df = get_clean_mfg_data(in_list_of_mfr,in_list_of_desc)
        if len(in_cleanmfg_df) > 0:
            out_cleanmanufacturer, input_details["Step"] = get_clean_manufacturer_from_mgf(
                input_details,in_line_item_detail["MFR_NM"],in_line_item_detail["ITM_LDSC"],
                in_cleanmfg_df,is_rental)

        if out_cleanmanufacturer is None or str(out_cleanmanufacturer) == "":
            vdesc = re.sub(r'^[^a-zA-Z0-9]+', '', in_line_item_detail["ITM_LDSC"])

            if any(wire in vdesc for wire in Config.WIRE_TYPES):
                out_cleanmanufacturer = "GENERIC WIRE"
            if re.match(r'^LOT[:;_^]', str(vdesc).upper().strip()):
                out_cleanmanufacturer = "LOT"
        if out_cleanmanufacturer == "LOT":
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

        return (out_cleanmanufacturer,in_cleanmfg_df,in_cleanmfg_for_pomfr_df,in_pomanufacturer,
                is_mfg_query_executed ,is_po_query_executed ,
                ispomfg_query_executed , is_ai_call_needed,
                input_details["Step"],is_identified_from_lot)


    if (
        (str(out_cleanmanufacturer).upper() is None
         or out_cleanmanufacturer == ""
         or str(out_cleanmanufacturer).upper() in ExcludedCleanMFR
        )
        and str(in_ponumber) != ""):
        if str(out_cleanmanufacturer).upper() == "LOT":
            is_identified_from_lot = True
            is_ai_call_needed = False
        else:
            is_ai_call_needed = True

        tempmfr = out_cleanmanufacturer
        out_cleanmanufacturer = None
        """
            Step 6: Try to Match using PO Manufacturer
        """

        if in_pomanufacturer == "" and not is_po_query_executed :
            is_po_query_executed  = True
            in_pomanufacturer = get_manufacturer_from_po(input_details,in_ponumber)

        if in_pomanufacturer != "":
            if not  ispomfg_query_executed :
                ispomfg_query_executed  = True
                in_cleanmfg_for_pomfr_df = get_clean_mfg_data([in_pomanufacturer],in_list_of_desc)

            if len(in_cleanmfg_for_pomfr_df) >0:


                out_cleanmanufacturer, input_details["Step"] = get_clean_manufacturer_from_mgf(
                    input_details,in_pomanufacturer,"",in_cleanmfg_for_pomfr_df,is_rental)


        if out_cleanmanufacturer is None or out_cleanmanufacturer == "":
            out_cleanmanufacturer = tempmfr
        else:
            input_details["Step"] = "Step -6"
        if str(out_cleanmanufacturer).upper() != "LOT" and is_identified_from_lot:
            is_ai_call_needed = False
        else:
            is_ai_call_needed = True

    if out_cleanmanufacturer is None or out_cleanmanufacturer == "":
        """
            Step 7 : Additional Conditions:
                1. In the excel which has description list, add another sheet. This sheet will have
                   Search term, CLN Manufacturer.
                2. The search term needs to be searched in the description.
                3. Before searching first sort the search terms in the order of highest
                   length first.For example, if SOUTHWIRE INFRASTRUCTURE and SOUTHWIREare 2
                   search terms.. So 1st one having greater length will be searched first.
                4. As soon as a search term is found the loopwill break and
                   the CLN Manufacturer will be assigned to the line item.
        """
        input_details["Step"] = "Step 7"
        if len(gbl_DiscList_df) == 0:
            get_description_list_as_dict()
        line_desc = in_line_item_detail["ITM_LDSC"]
        out_cleanmanufacturer = get_clean_mfr_from_disc_list(gbl_DiscList_df,line_desc)

    if out_cleanmanufacturer is None or out_cleanmanufacturer == "":
        # if str(is_rental).upper() == "Y":
        #     out_cleanmanufacturer = "RENTAL - "+str(os.getenv('DefaultManufacturer'))
        # else:
        out_cleanmanufacturer = Config.DEFAULT_MANUFACTURER

    return (out_cleanmanufacturer,in_cleanmfg_df,in_cleanmfg_for_pomfr_df,
            in_pomanufacturer,is_mfg_query_executed ,is_po_query_executed ,
            ispomfg_query_executed , is_ai_call_needed,
            input_details["Step"], is_identified_from_lot)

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


def get_mdm_item_master_data(input_details,in_list_of_aks,in_list_of_upc,in_list_of_mpn):
    conditions = []

    if in_list_of_aks:
        formatted_aks = ', '.join(f"'{item}'" for item in in_list_of_aks)
        conditions.append(f"AKS_PRT_NUM IN ({formatted_aks})")

    if in_list_of_upc:
        # formatted_upc = ', '.join(f"'{normalize_upc_1(trim_leading_zeros(item))}'"
        # for item in in_list_of_upc)
        # conditions.append(f"UPC_CD IN ({formatted_upc})")
        formatted_upc = ', '.join(f"'{validate_upc(item)}'" for item in in_list_of_upc)
        conditions.append(f"UPC_CD IN ({formatted_upc})")


        # formatted_upc = ', '.join(f"'{item}'" for item in in_list_of_upc)
        # conditions.append(f"UPC_CD IN ({formatted_upc})")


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

    mdm_itemmaster_df = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                            Azure_password, temp_sql_query)
    return mdm_itemmaster_df

def update_trkg_and_dtl(clean_manufacturer,is_ai_call_needed,if_identified_step_name,
                     processed_status,is_identified_from_lot,match_key,ivce_num,
                     is_line_status_has_value):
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
                    CLN_MFR_AI_NM = '{str(processed_status.loc[
                        processed_status.index[0], 'CLN_MFR_AI_NM']).replace("'","''")}',
                    CLN_MFR_PRT_NUM = '{str(processed_status.loc[
                        processed_status.index[0], 'CLN_MFR_PRT_NUM']).replace("'","''")}',
                    CLN_AKS_PRT_NUM = '{str(processed_status.loc[
                        processed_status.index[0], 'CLN_AKS_PRT_NUM'])}',
                    CLN_UPC_NUM = '{str(processed_status.loc[
                        processed_status.index[0], 'CLN_UPC_NUM'])}',
                    CLN_UNSPSC_CD = '{str(processed_status.loc[
                        processed_status.index[0], 'CLN_UNSPSC_CD'])}',
                    CLN_DESC_LDSC = '{str(processed_status.loc[
                        processed_status.index[0], 'CLN_DESC_LDSC']).replace("'","''")}',
                    IVCE_LNE_STAT = '{str(processed_status.loc[
                        processed_status.index[0], 'IVCE_LNE_STAT'])}',
                    {verification_comment}IVCE_VRFN_IND = '{str(processed_status.loc[
                        processed_status.index[0], 'IVCE_VRFN_IND'])}',
                    REC_UPDD_BY_ID = 'PY-SRDC-HIST',
                    REC_UPDD_DTTM = GETDATE(),
                    {rental_comment}RNTL_IND = '{str(processed_status.loc[
                        processed_status.index[0], 'RNTL_IND'])}',
                    CTGY_ID = '{str(processed_status.loc[
                        processed_status.index[0], 'CTGY_ID'])}'
                WHERE
                    IVCE_NUM = '{ivce_num}'
                    AND IVCE_LNE_STAT IS NULL
                    AND UPPER(
                            REPLACE(
                                REPLACE(
                                    REPLACE(
                                        LTRIM(RTRIM(ISNULL(MFR_NM, '') +
                                        ISNULL(MFR_PRT_NUM, '') + ISNULL(ITM_LDSC, ''))),
                                        ' ', ''       -- remove spaces
                                    ),
                                    CHAR(13), ''     -- remove carriage returns
                                ),
                                CHAR(10), ''         -- remove line feeds
                            )
                        ) = UPPER(
                            REPLACE('{match_key}', ' ', '')
                        )
            """ #nosec
        params = None
        # time.sleep(0.1)
        # set_db_records(Azure_server, Azure_database, Azure_username, Azure_password,
        # temp_sql_query)

    elif isinstance(clean_manufacturer, str):
        clean_manufacturer = clean_manufacturer.upper()
        line_stat_comment = ''
        mfr_nm_comment = ''
        verify_stat_comment = ''

        if (clean_manufacturer in ['FREIGHT','LABOR','FEE','TAX','LOT','AP ADJUSTMENT']
            or  "GENERIC" in clean_manufacturer or is_identified_from_lot):
            tempmfr = clean_manufacturer
            if is_identified_from_lot:
                tempmfr = "LOT"
            if "GENERIC" in clean_manufacturer:
                tempmfr = "GENERIC"
        elif str(clean_manufacturer) != 'UNDEFINED':
            tempmfr = "MATERIAL"
            verify_stat_comment = '--'
            mfr_nm_comment = '--'
            line_stat_comment = '--'
        elif str(clean_manufacturer) == 'UNDEFINED':
            tempmfr = "MATERIAL"
            verify_stat_comment = '--'
            mfr_nm_comment = '--'
            line_stat_comment = '--'



        temp_sql_query = "SELECT CTGY_ID FROM AIML.IVCE_XCTN_CLSFR_CTGY_DTL WHERE CTGY_NM = ?"
        category_list = get_db_records_as_df(Azure_server, Azure_database,
                                            Azure_username, Azure_password,
                                            temp_sql_query,(tempmfr,))
        classification_id = str(category_list.loc[category_list.index[0], 'CTGY_ID'])

        vstatus = "AI"

        if str(clean_manufacturer).upper() in ExcludedCleanMFR:
            is_ai_call_needed = False
            line_stat_comment = '--'
            if not is_line_status_has_value:
                mfr_nm_comment = '--'

        if not is_ai_call_needed:
            vstatus = "RC-RPA"
            verification_status = "N"

        temp_sql_query = f"""
                                UPDATE RPAO.IVCE_DTL WITH (ROWLOCK)
                                SET {mfr_nm_comment}CLN_MFR_AI_NM = '{clean_manufacturer}',
                                    {line_stat_comment}IVCE_LNE_STAT = '{vstatus}',
                                    {verify_stat_comment}IVCE_VRFN_IND = '{verification_status}',
                                    CTGY_ID = '{classification_id}',
                                    REC_UPDD_BY_ID = 'PY-SRDC-HIST',
                                    REC_UPDD_DTTM = GETDATE()
                                WHERE IVCE_NUM = '{ivce_num}'
                                        AND UPPER(
                                                REPLACE(
                                                    REPLACE(
                                                        REPLACE(
                                                            LTRIM(RTRIM(ISNULL(MFR_NM, '') +
                                                            ISNULL(MFR_PRT_NUM, '') +
                                                            ISNULL(ITM_LDSC, ''))),
                                                            ' ', ''       -- remove spaces
                                                        ),
                                                        CHAR(13), ''     -- remove carriage returns
                                                    ),
                                                    CHAR(10), ''         -- remove line feeds
                                                )
                                            ) = UPPER(
                                                REPLACE('{match_key}', ' ', '')
                                            )
                        """ # nosec
        params = None

    elif isinstance(clean_manufacturer, pd.Series):
        verification_status = "Y"
        if str(clean_manufacturer['MFR_NM']).upper() in ExcludedCleanMFR:
            temp_mfr = "GENERIC"
        else:
            temp_mfr = "MATERIAL"
        temp_sql_query = ("select CTGY_ID from AIML.IVCE_XCTN_CLSFR_CTGY_DTL where CTGY_NM = ? "
                          "ORDER BY IVCE_XCTN_CLSFR_CTGY_DTL_UID ASC")
        category_list = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                            Azure_password, temp_sql_query,(temp_mfr,))
        classification_id = str(category_list.loc[category_list.index[0], 'CTGY_ID'])

        # if str(clean_manufacturer['SRC_NM']) != "RPAO_IVCE_DTL":
        #     verification_status = 'Y'

        is_ai_call_needed = False
        temp_sql_query = """
            UPDATE RPAO.IVCE_DTL WITH (ROWLOCK)
            SET
                CLN_MFR_AI_NM = ?,
                CLN_MFR_PRT_NUM = ?,
                CLN_AKS_PRT_NUM = ?,
                CLN_UPC_NUM = ?,
                CLN_UNSPSC_CD = ?,
                IVCE_LNE_STAT = 'RC-RPA',
                IVCE_VRFN_IND = ?,
                REC_UPDD_BY_ID = 'PY-SRDC-HIST',
                REC_UPDD_DTTM = GETDATE(),
                CTGY_ID = ?
            WHERE IVCE_NUM = ?
                AND UPPER(
                        REPLACE(
                            REPLACE(
                                REPLACE(
                                    LTRIM(RTRIM(ISNULL(MFR_NM, '') +
                                    ISNULL(MFR_PRT_NUM, '') + ISNULL(ITM_LDSC, ''))),
                                    ' ', ''       -- remove spaces
                                ),
                                CHAR(13), ''     -- remove carriage returns
                            ),
                            CHAR(10), ''         -- remove line feeds
                        )
                    ) = UPPER(
                        REPLACE(?, ' ', '')
                    )
        """
        params =  (clean_manufacturer['MFR_NM'],clean_manufacturer['MPN'],clean_manufacturer['APN'],
                  clean_manufacturer['UPC'],clean_manufacturer['UNSPSC_CD'],verification_status,
                  classification_id,ivce_num,match_key)
    if str(processed_status).lower() != "false":
        write_tracing_logs(
            ['Action', 'IvceNum', 'MatchKey', 'ParentDTLID', 'ParentStat'],
            [
                'COPY_FROM_PARENT',
                ivce_num,
                match_key,
                str(processed_status.loc[processed_status.index[0], 'IVCE_DTL_UID']),
                str(processed_status.loc[processed_status.index[0], 'IVCE_LNE_STAT'])
            ],
            "PreProcessedLog_" + datetime.now().strftime("%Y-%m-%d-%H")
        )
    time.sleep(0.1)
    set_db_records(Azure_server, Azure_database,Azure_username,
                Azure_password, temp_sql_query,params)


    temp_sql_query = """
                        SELECT
                            IVCE_DTL_UID
                        FROM RPAO.IVCE_DTL WITH (NOLOCK)
                        WHERE
                            IVCE_NUM = ?
                            AND UPPER(
                                    REPLACE(
                                        REPLACE(
                                            REPLACE(
                                                LTRIM(RTRIM(ISNULL(MFR_NM, '') +
                                                ISNULL(MFR_PRT_NUM, '') + ISNULL(ITM_LDSC, ''))),
                                                ' ', ''       -- remove spaces
                                            ),
                                            CHAR(13), ''     -- remove carriage returns
                                        ),
                                        CHAR(10), ''         -- remove line feeds
                                    )
                                ) = UPPER(
                                    REPLACE(?, ' ', '')
                                )
                    """
    list_of_dtl_ids_df = get_db_records_as_df(Azure_server, Azure_database,
                                            Azure_username, Azure_password,
                                            temp_sql_query,(ivce_num,match_key))
    for index, row in list_of_dtl_ids_df.iterrows():
        tempdtl_id = str(row['IVCE_DTL_UID'])

        if str(processed_status).lower() != "false":
            temp_sql_query = """
                                MERGE INTO [RPAO].[IVCE_TRKG_MSTR] AS TARGET WITH (ROWLOCK)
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
                                        IVCE_DTL_ID AS PRNT_IVCE_DTL_ID,
                                        IVCE_AI_XCTD_DAT_DESC,
                                        IVCE_CLN_CTGY_IDFN_STEP_NM,
                                        IVCE_AI_SRCH_URL_LDSC
                                    FROM RPAO.IVCE_TRKG_MSTR WITH (NOLOCK)
                                    WHERE IVCE_DTL_ID = ?
                                ) AS SRC
                                ON TARGET.IVCE_DTL_ID = SRC.IVCE_DTL_ID
                                WHEN MATCHED THEN
                                    UPDATE SET
                                        TARGET.IVCE_CLN_MFR_NM_CONFDC_PERC     =
                                        SRC.IVCE_CLN_MFR_NM_CONFDC_PERC,
                                        TARGET.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC =
                                        SRC.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                                        TARGET.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC =
                                        SRC.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                                        TARGET.IVCE_CLN_UPC_NUM_CONFDC_PERC     =
                                        SRC.IVCE_CLN_UPC_NUM_CONFDC_PERC,
                                        TARGET.IVCE_CLN_UNSPSC_CONFDC_PERC      =
                                        SRC.IVCE_CLN_UNSPSC_CONFDC_PERC,
                                        TARGET.IVCE_CLN_MFR_NM_IDFN_STEP_NM     =
                                        SRC.IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                                        TARGET.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM=
                                        SRC.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                                        TARGET.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM=
                                        SRC.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                                        TARGET.IVCE_CLN_UPC_IDFN_STEP_NM        =
                                        SRC.IVCE_CLN_UPC_IDFN_STEP_NM,
                                        TARGET.IVCE_CLN_UNSPSC_IDFN_STEP_NM     =
                                        SRC.IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                                        TARGET.IVCE_USR_CMNT_DESC               =
                                        SRC.IVCE_USR_CMNT_DESC,
                                        TARGET.IVCE_ISS_CTGY_VAL                =
                                        SRC.IVCE_ISS_CTGY_VAL,
                                        TARGET.IVCE_ADT_LG_DESC                 =
                                        SRC.IVCE_ADT_LG_DESC,
                                        TARGET.IVCE_MNL_UPD_DESC                =
                                        SRC.IVCE_MNL_UPD_DESC,
                                        TARGET.PRNT_IVCE_DTL_ID                 =
                                        SRC.PRNT_IVCE_DTL_ID,
                                        TARGET.IVCE_AI_XCTD_DAT_DESC            =
                                        SRC.IVCE_AI_XCTD_DAT_DESC,
                                        TARGET.IVCE_CLN_CTGY_IDFN_STEP_NM       =
                                        SRC.IVCE_CLN_CTGY_IDFN_STEP_NM,
                                        TARGET.IVCE_AI_SRCH_URL_LDSC            =
                                        SRC.IVCE_AI_SRCH_URL_LDSC,
                                        TARGET.REC_UPDD_DTTM                    = GETDATE(),
                                        TARGET.REC_UPDD_BY_ID                   = 'PY-SRDC-HIST'
                                WHEN NOT MATCHED BY TARGET THEN
                                    INSERT (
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
                                        SRC.IVCE_DTL_ID,
                                        SRC.IVCE_CLN_MFR_NM_CONFDC_PERC,
                                        SRC.IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC,
                                        SRC.IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC,
                                        SRC.IVCE_CLN_UPC_NUM_CONFDC_PERC,
                                        SRC.IVCE_CLN_UNSPSC_CONFDC_PERC,
                                        SRC.IVCE_CLN_MFR_NM_IDFN_STEP_NM,
                                        SRC.IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM,
                                        SRC.IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM,
                                        SRC.IVCE_CLN_UPC_IDFN_STEP_NM,
                                        SRC.IVCE_CLN_UNSPSC_IDFN_STEP_NM,
                                        GETDATE(),
                                        'PY-SRDC-HIST',
                                        SRC.IVCE_USR_CMNT_DESC,
                                        SRC.IVCE_ISS_CTGY_VAL,
                                        SRC.IVCE_ADT_LG_DESC,
                                        SRC.IVCE_MNL_UPD_DESC,
                                        SRC.PRNT_IVCE_DTL_ID,
                                        SRC.IVCE_AI_XCTD_DAT_DESC,
                                        SRC.IVCE_CLN_CTGY_IDFN_STEP_NM,
                                        SRC.IVCE_AI_SRCH_URL_LDSC
                                    );
                            """
            set_db_records(Azure_server, Azure_database, Azure_username,
                         Azure_password, temp_sql_query,
                         (tempdtl_id,
                          str(processed_status.loc[processed_status.index[0], 'IVCE_DTL_UID'])))



        elif if_identified_step_name in ['APN', 'UPC', 'NM']:

            tempif_identified_stepname = "RPA-"+if_identified_step_name
            vother_field = tempif_identified_stepname
            vother_perc= 100
            if tempif_identified_stepname == 'RPA-LOT' or tempif_identified_stepname == "RPA-NM":
                vother_field = "RPA-UNDEFINED"
                vother_perc = 0

            temp_sql_query = """
                                SELECT IVCE_TRKG_MSTR_UID
                                FROM [RPAO].[IVCE_TRKG_MSTR]  WITH (NOLOCK) WHERE IVCE_DTL_ID = ?
                                """
            tracking_record = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                                  Azure_password, temp_sql_query,(tempdtl_id))
            if len(tracking_record) >0:
                temp_sql_query = """
                                    UPDATE [RPAO].[IVCE_TRKG_MSTR]  WITH (ROWLOCK)
                                    SET IVCE_CLN_MFR_NM_CONFDC_PERC = 100,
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
                                        REC_UPDD_DTTM = GETDATE(),REC_UPDD_BY_ID = 'PY-SRDC-HIST'
                                    where IVCE_TRKG_MSTR_UID = ?
                                """
                params = (vother_perc,vother_perc,vother_perc,vother_perc,
                          tempif_identified_stepname,
                          vother_field,vother_field,vother_field,
                          vother_field,tempif_identified_stepname,
                          int(tracking_record.iloc[0, 0]))
            else:
                temp_sql_query = """
                                    INSERT INTO [RPAO].[IVCE_TRKG_MSTR] WITH (ROWLOCK)
                                        ([IVCE_DTL_ID],[IVCE_CLN_MFR_NM_CONFDC_PERC],
                                        [IVCE_CLN_MFR_PRT_NUM_CONFDC_PERC],
                                        [IVCE_CLN_AKS_PRT_NUM_CONFDC_PERC],
                                        [IVCE_CLN_UPC_NUM_CONFDC_PERC]
                                        ,[IVCE_CLN_UNSPSC_CONFDC_PERC],
                                        [IVCE_CLN_MFR_NM_IDFN_STEP_NM],
                                        [IVCE_CLN_MFR_PRT_NUM_IDFN_STEP_NM],
                                        [IVCE_CLN_AKS_PRT_NUM_IDFN_STEP_NM]
                                        ,[IVCE_CLN_UPC_IDFN_STEP_NM],
                                        [IVCE_CLN_UNSPSC_IDFN_STEP_NM],
                                        [REC_CRTD_DTTM],[REC_CRTD_BY_ID],
                                        [REC_UPDD_DTTM],[REC_UPDD_BY_ID])
                                    VALUES
                                        (?,
                                        100,?,?,?,?,
                                        ?,?,?,?,?,
                                        GETDATE(),'PY-SRDC-HIST',GETDATE(),'PY-SRDC-HIST')
                                """
                params = (tempdtl_id,vother_perc,vother_perc,vother_perc,vother_perc,
                          tempif_identified_stepname,vother_field,vother_field,vother_field,vother_field)
            set_db_records(Azure_server, Azure_database, Azure_username,
                         Azure_password, temp_sql_query,params)
    return is_ai_call_needed

def update_api_error_invoice_dtl(detail_id_list,status):
    detail_id_list = "(" + ",".join(f"'{v}'" for v in detail_id_list) + ")"
    # temp_sql_query = f"""
    #                     UPDATE RPAO.IVCE_DTL WITH (ROWLOCK)
    #                     SET
    #                         IVCE_LNE_STAT = '{status}',
    #                         REC_UPDD_BY_ID = 'PY-SRDC-HIST',
    #                         REC_UPDD_DTTM = GETDATE()
    #                     WHERE
    #                         IVCE_DTL_UID IN {detail_id_list}
    #                 """ # nosec
    # set_db_records(Azure_server, Azure_database, Azure_username, Azure_password, temp_sql_query)

def is_discount_line_strict(description: str):
    """
    Returns True only if the line contains exclusively 'promotion(s)', 'discount(s)', or 'rebate(s)'
    and minor connectors like 'and', '&', or commas.
    """
    if not description:
        return False

    text = description.lower()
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
        w in words for w in ['promotion', 'promotions', 'discount',
                             'discounts', 'rebate', 'rebates']
    )

def identify_discount_item(description):
    description = description.lower().replace("and"," ").replace("&"," ")
    if is_discount_line_strict(description):
        return "DISCOUNTS"
    return ""

def clean_up_engine(hdr_id,po_num,env,is_rental,source_value,invoice_details_df,
                  input_details,ai_detail_id_list,bulk_ai_call):
    hdr_start_time = time.perf_counter()
    error_flag = False
    error_message = ""
    is_has_detail_ids=False
    list_detail_id = []
    api_response = {}

    print("PROCESS STARTED FOR : "+ hdr_id)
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
                                                UPPER(ISNULL(MFR_NM, '') + ISNULL(MFR_PRT_NUM, '')
                                                + ISNULL(ITM_LDSC, ''))
                                            ORDER BY IVCE_DTL_UID
                                        ) AS rn
                                FROM RPAO.IVCE_DTL WITH (NOLOCK)
                                WHERE IVCE_HDR_ID = ?
                                )
                                SELECT *
                                FROM DistinctDesc
                                WHERE rn = 1;
                        """
        invoice_details_df = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                                 Azure_password, temp_sql_query,(hdr_id,))

    if len(invoice_details_df) >0:
        list_of_aks = [
            item for item in invoice_details_df['AKS_PRT_NUM'].dropna()
            if str(item).upper() != 'NULL']
        list_of_upc = [
            item for item in invoice_details_df['UPC_CD'].dropna() if str(item).upper() != 'NULL']
        list_of_mpn = [
            item for item in invoice_details_df['MFR_PRT_NUM'].dropna()
            if str(item).upper() != 'NULL']
        list_of_mfr = [
            item for item in invoice_details_df['MFR_NM'].dropna() if str(item).upper() != 'NULL']
        list_of_desc = [
            item for item in invoice_details_df['ITM_LDSC'].dropna() if str(item).upper() != 'NULL']

        mdm_itemmaster_df = get_mdm_item_master_data(
            input_details,list_of_aks,list_of_upc,list_of_mpn
        )
        cleanmfg_df = pd.DataFrame()
        cleanmfg_forpo_mfr_df = pd.DataFrame()

        po_manufacturer  = ""
        is_identified_from_lot = False
        is_mfg_query_executed  = False
        is_po_query_executed  = False
        ispomfg_query_executed = False
        error_message = ""

        step_name = ""

        for dtl_index, row in invoice_details_df.iterrows():
            print(f"HDR ID - {str(hdr_id)} | DTL_ID - {str(row['IVCE_DTL_UID'])} "
                  "Started - {str(dtl_index+1)} out of {str(len(invoice_details_df))}")
            dtl_start_time = time.perf_counter()
            ivce_num = str(row['IVCE_NUM'])
            step_name = ""
            input_details['DTL_ID'] = str(row['IVCE_DTL_UID'])
            is_ai_call_needed = True
            item_desc = str(row['ITM_LDSC'])
            processed_status = False
            match_key = ((row['MFR_NM'] or '').strip() +
                        (row['MFR_PRT_NUM'] or '').strip() +
                        (row['ITM_LDSC'] or '').strip()).upper()

            match_key = match_key.replace("\n", " ").strip().upper().replace("'","''")
            # if row['IVCE_LNE_STAT'] == None:
            #     processed_status = identify_processed_status(match_key,ivce_num , hdr_id)
            try:
                clean_manufacturer = ""
                if str(processed_status).lower() != "false":
                    pass

                elif str(item_desc).upper() == "FEE" or str(item_desc).upper() == "TAX":
                    clean_manufacturer = str(item_desc).upper()
                    is_ai_call_needed = False
                    step_name = "NM"
                    print("No need to process Cleanup engine...")
                elif (str(item_desc).upper() == "FREIGHT"
                      or str(item_desc).upper() == "FREIGHT - LINE ITEM"):
                    clean_manufacturer = "FREIGHT"
                    is_ai_call_needed = False
                    step_name = "NM"
                    print("No need to process Cleanup engine...")
                elif str(item_desc).upper() == "ADJUSTMENTS":
                    clean_manufacturer = "AP ADJUSTMENT"
                    is_ai_call_needed = False
                    step_name = "NM"
                    print("No need to process Cleanup engine...")
                else:
                    clean_manufacturer = identify_discount_item(str(item_desc))
                    if clean_manufacturer == "":
                        clean_manufacturer,cleanmfg_df,
                        cleanmfg_forpo_mfr_df ,po_manufacturer ,
                        is_mfg_query_executed ,is_po_query_executed ,
                        ispomfg_query_executed ,is_ai_call_needed,
                        step_name,is_identified_from_lot = get_clean_manufacturer(input_details,row,
                                                                            mdm_itemmaster_df,
                                                                            list_of_mfr,
                                                                            list_of_desc,
                                                                            po_num,
                                                                            cleanmfg_df,
                                                                            cleanmfg_forpo_mfr_df ,
                                                                            po_manufacturer ,
                                                                            is_mfg_query_executed ,
                                                                            is_po_query_executed ,
                                                                            ispomfg_query_executed,
                                                                            is_rental)
                    else:
                        is_ai_call_needed = False
                        step_name = "NM"
                        print("No need to process Cleanup engine...")
                    if isinstance(clean_manufacturer, str) and clean_manufacturer == "GENERIC WIRE":
                        is_ai_call_needed = False
                        step_name = "GW"
                        print("No need to process Cleanup engine...")

                is_line_status_has_value = (str(row['IVCE_LNE_STAT']) == ''
                                            or str(row['IVCE_LNE_STAT']).lower() == 'none')
                is_ai_call_needed = update_trkg_and_dtl(clean_manufacturer,is_ai_call_needed,
                                                  step_name,processed_status,is_identified_from_lot,
                                                  match_key,ivce_num,is_line_status_has_value)
                if is_ai_call_needed:
                    list_detail_id.append(str(row['IVCE_DTL_UID']))

            except Exception as e:
                tb = traceback.format_exc()
                error_message += f"DTL ID:- {str(row['IVCE_DTL_UID'])} - Error Message:- {e}"
                error_flag = True
            end_time = time.perf_counter()
            write_tracing_logs(['Status','DTL_ID','StartTime','EndTime','ExecutionTime(s)'],
                    ['FAILED' if error_flag else 'SUCCESS',input_details['DTL_ID'],
                     dtl_start_time,end_time,round(end_time - dtl_start_time, 3)],
                    input_details['PerfomanceTest_DTL_LOG'])
            print(f"HDR ID - {str(hdr_id)} | DTL_ID - {str(row['IVCE_DTL_UID'])} "
                  "Ended - {str(dtl_index+1)} out of {str(len(invoice_details_df))}")


        api_response = {}
        if not bulk_ai_call:
            if list_detail_id:
                is_has_detail_ids = True
                print("Calling the API!!!")
                ai_detail_id_list = ai_detail_id_list + list_detail_id
                try:
                    uuid_val = str(uuid.uuid4())
                    api_response = call_ai_api(list_detail_id,uuid_val)
                    if api_response["Status"] == "FAILED":
                        status = api_response["Status"]
                        error_message = api_response["StepFailed"]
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
                if status == "FAILED":
                    update_api_error_invoice_dtl(list_detail_id,"AI_API_ERROR")
                else:
                    update_api_error_invoice_dtl(list_detail_id,"AI")

            else:
                is_has_detail_ids = False
                print("No IDs for AI call")
        else:
            if list_detail_id:
                is_has_detail_ids = True
                print("AI Detail List loaded !!! ", list_detail_id)
                ai_detail_id_list = ai_detail_id_list + list_detail_id
            else:
                is_has_detail_ids = False
                print("No IDs for AI call")

        print(f"Process Completed for : {hdr_id}")
        write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR',
                          'DESC','MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
                         ["Process Completed for : "+str(hdr_id),
                          "","","","","","","","","","","",""],
                         input_details['DetailLogFileName'])
        status = "COMPLETED"

    else:
        print(f"Process Done No Records for : {hdr_id}")
        write_tracing_logs(['Status','DTL_ID','APN','UPC','MPN','MFR','DESC',
                          'MatchedFrom','CLN_MFR','REF1','REF2','REF3'],
                         ["Process Done No Records for"+str(hdr_id),
                          "","","","","","","","","","","",""],
                         input_details['DetailLogFileName'])
        status = "NORECORDS"


    if error_flag:
        status = "FAILED"


    end_time = time.perf_counter()
    print(f"HDR ID: {hdr_id} | Processing time: {round(end_time - hdr_start_time, 3)} seconds | "
          "For {str(len(invoice_details_df))} line items ")
    write_tracing_logs(['Status','HDR_ID','DTL_COUNT','StartTime','EndTime','ExecutionTime(s)'],
                    [status,hdr_id,str(len(invoice_details_df)),
                     hdr_start_time,end_time,round(end_time - hdr_start_time, 3)],
                    input_details['PerfomanceTest_HDR_LOG'])

    output_details = {}
    output_details['FileName'] = input_details['DetailLogFileName']
    output_details['Status'] = status
    output_details['ErrorMessage'] = error_message
    output_details["Comment"] = api_response

    return output_details,ai_detail_id_list,is_has_detail_ids,list_detail_id


def bulk_update_queue_status(status_value, comment, queue_ids):
    # error_message = str(error_message).replace("'",'"')
    comment = str(comment).replace("'",'"')
    status_value = status_value.upper()

    temp_sql_query = f"""
                                        UPDATE RPAO.SPND_RPT_MSTR WITH (ROWLOCK)
                                        SET REC_STAT_VAL = '{status_value}',
                                            SPND_RPT_MSTR_NT = '{comment}',
                                            REC_UPDD_BY_ID = 'PY-SRDC-HIST',
                                            REC_UPDD_DTTM = GETDATE()
                                        WHERE
                                            SPND_RPT_UID IN ({queue_ids});
                                """ # nosec
    time.sleep(0.1)
    set_db_records(Azure_server, Azure_database, Azure_username, Azure_password, temp_sql_query)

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
                                                REC_UPDD_BY_ID = 'PY-SRDC-HIST',
                                                REC_UPDD_DTTM = GETDATE()
                                            WHERE
                                                SPND_RPT_UID = ?;
                        """
        params_values = (status_value,queue_id)
    else:
        temp_sql_query = """
                                            UPDATE RPAO.SPND_RPT_MSTR WITH (ROWLOCK)
                                            SET REC_STAT_VAL = ?,
                                                SPND_RPT_MSTR_NT = ?,
                                                REC_UPDD_BY_ID = 'PY-SRDC-HIST',
                                                REC_UPDD_DTTM = GETDATE(),
                                                RTRY_CNT = ?,
                                                ERR_MSG_SDSC = ?
                                            WHERE
                                                SPND_RPT_UID = ?;
                                    """
        params_values = (status_value,comment,retry_count,error_message,queue_id)
    time.sleep(0.1)
    set_db_records(Azure_server, Azure_database, Azure_username,
                 Azure_password, temp_sql_query, params_values)

    return status_value

def create_new_queue(header_id,po_number,source_value,is_rental,retry_count,server_detail,status):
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
                            VALUES ( ?, ?, ?, ?, ?,?,GETDATE(),
                            'PY-SRDC-HIST',GETDATE(),'PY-SRDC-HIST',?);
                    """
    set_db_records(Azure_server, Azure_database, Azure_username,
                 Azure_password, temp_sql_query,
                 (header_id,po_number,source_value,is_rental,status,retry_count,server_detail))

def process_queue_items(env,top_count,max_retry_count,source_value,queue_status,server_detail):
    initialize_variable(env)
    bulk_ai_call = True
    id_details_map = {}
    api_status_list = {}
    new_uuid = str(uuid.uuid4())

    ai_detail_id_list = []
    input_details = {
                                "DetailLogFileName":f"DetailLog_{datetime.now().strftime('%Y-%m-%d-%H')}",
                                "ProcessingLogTimeFileName": (
                                    f"PROCESSINGLOGTime_{datetime.now().strftime('%Y-%m-%d-%H')}"),
                                "PerfomanceTest_DTL_LOG": (
                                    f"PerfomanceTest_DTL_LOG_{datetime.now().strftime('%Y-%m-%d-%H')}"),
                                "PerfomanceTest_HDR_LOG": (
                                    f"PerfomanceTest_HDR_LOG_{datetime.now().strftime('%Y-%m-%d-%H')}")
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
                                        CHARINDEX('"', SPND_RPT_MSTR_NT,
                                        CHARINDEX('"ID": "', SPND_RPT_MSTR_NT) + 7)
                                            - (CHARINDEX('"ID": "', SPND_RPT_MSTR_NT) + 7)
                                    )
                                ELSE ''
                            END AS ID
                        FROM
                            RPAO.SPND_RPT_MSTR WITH (NOLOCK)
                        WHERE
                            (
                                REC_STAT_VAL = '{queue_status}'
                                OR
                                (REC_STAT_VAL = 'AI-PENDING' AND
                                REC_UPDD_DTTM < DATEADD(MINUTE, -30, GETDATE()))
                            )
                            AND (SRC_NM = '{source_value}' OR SRC_NM = '{source_value}-RETRIED')
                            AND SPND_RPT_MSTR_NT LIKE '{server_detail}%'
                        ORDER BY SPND_RPT_UID ASC
                        """ # nosec

    queue_details_df = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                           Azure_password, temp_sql_query)

    if len(queue_details_df) > 0:
        lst_header_id = [item for item in queue_details_df['IVCE_HDR_ID'].dropna()]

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
                                                UPPER(ISNULL(MFR_NM, '') + ISNULL(MFR_PRT_NUM, '')
                                                + ISNULL(ITM_LDSC, ''))
                                            ORDER BY IVCE_DTL_UID
                                        ) AS rn
                                FROM RPAO.IVCE_DTL WITH (NOLOCK)
                                WHERE IVCE_HDR_ID IN ({formatted_header_ids})
                                )
                                SELECT *
                                FROM DistinctDesc
                                WHERE rn = 1;
                            """ # nosec

        invoice_details_df = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                                 Azure_password, temp_sql_query)
        if len(invoice_details_df) >0:
            status_response = {}
            list_of_queues  = []
            api_response = {}
            for queue_index, row in queue_details_df.iterrows():
                queue_id = str(row['SPND_RPT_UID'])
                update_queue_status("INPROGRESS",str(server_detail)+"",queue_id,1,"",3)
                is_has_detail_ids = False
                print("Multiple Record Processing : "+str(queue_index+1))
                try:
                    exists_uuid = str(row['ID'])
                    if str(exists_uuid) == "":
                        exists_uuid = new_uuid
                    header_id = str(row['IVCE_HDR_ID'])
                    invoice_details_df['IVCE_HDR_ID'] =invoice_details_df['IVCE_HDR_ID'].astype(str)
                    temp_invoicedetails_df = invoice_details_df[
                        (invoice_details_df['IVCE_HDR_ID'] == str(header_id))]
                    po_number = str(row['PRCH_ORDR_NUM'])
                    is_rental = str(row['IS_RNTL_FLG'])
                    source_value = str(row['SRC_NM'])
                    queue_id = str(row['SPND_RPT_UID'])

                    retry_count = int(row['RTRY_CNT'])
                    input_details["HeaderID"] = header_id
                    input_details["PoNumber"] = po_number

                    (
                        status_response,ai_detail_id_list,
                        is_has_detail_ids,detail_id_list
                    )= clean_up_engine(
                        header_id,po_number,env,is_rental,source_value,temp_invoicedetails_df,
                        input_details,ai_detail_id_list,bulk_ai_call)
                    if is_has_detail_ids:
                        if exists_uuid in id_details_map:
                            id_details_map[exists_uuid].extend(detail_id_list)
                        else:
                            id_details_map[exists_uuid] = detail_id_list

                except Exception as e:
                    error_flag = "ERROR"
                    status_response["Comment"] = ""
                    status_response['FileName'] = input_details['DetailLogFileName']
                    status_response["Status"] = "ERROR"
                    status_response["ErrorMessage"] = e

                if (status_response["Status"].upper() == "COMPLETED"
                    and is_has_detail_ids and bulk_ai_call):
                    print("Queue Items added to the List")
                    update_queue_status(
                        "AI-PENDING",str(server_detail)+ " - "+ str(status_response["Comment"]),
                        queue_id,retry_count,status_response["ErrorMessage"],max_retry_count)
                    queue_updates = {
                                        "Status": status_response["Status"],
                                        "Comment":  status_response["Comment"],
                                        "QueueID": queue_id,
                                        "RetryCount": retry_count,
                                        "ErrorMessage":status_response["ErrorMessage"],
                                        "ID": exists_uuid
                                    }
                    list_of_queues .append(queue_updates)
                else:
                    status_response["Status"] = update_queue_status(
                        status_response["Status"],
                        str(server_detail)+ " - "+str(status_response["Comment"]),
                        queue_id,retry_count,status_response["ErrorMessage"],max_retry_count)

                    if status_response["Status"] == "RETRIED":
                        temp_source_value = source_value+"-"+status_response["Status"]
                        if status_response["Status"] not in source_value:
                            temp_source_value = source_value+"-"+status_response["Status"]
                        create_new_queue(header_id,po_number,temp_source_value,is_rental,retry_count,server_detail,"NEW")

                    error_flag = status_response["Status"]
                    if status_response["Status"] != "COMPLETED":
                        output_details['ErrorMessage'] +=(
                            f", {header_id}-{status_response['Status']}"
                        )


            if bulk_ai_call and len(ai_detail_id_list) >0:
                for uuid_val, detail_list in id_details_map.items():
                    try:
                        api_response = call_ai_api(detail_list,uuid_val)
                        print("Sending to AI-API")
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
                    if api_response["Status"] == "FAILED":
                        update_api_error_invoice_dtl(detail_list,"AI_API_ERROR")
                    else:
                        update_api_error_invoice_dtl(detail_list,"AI")
            else:
                print("Bulk AI Call: "+str(bulk_ai_call)+" | Detail List: "+str(ai_detail_id_list))

            if list_of_queues :
                print("looping through all the queue items...")
                vflag = False
                for each_queue in list_of_queues :
                    vstatus = "AI"+str(api_response["Status"])
                    try:
                        if str(vstatus) == "AISUCCESS":
                            vstatus = "COMPLETED"
                        status_response["Status"] = update_queue_status(
                            vstatus,str(server_detail)+ " - "
                            +str(each_queue['Comment'])+", "+str(api_status_list[each_queue['ID']]),
                            each_queue['QueueID'],each_queue['RetryCount'],
                            each_queue['ErrorMessage'],max_retry_count)

                        if str(status_response["Status"]) == "RETRIED":
                            temp_source_value =str(source_value)+"-"+str(status_response["Status"])
                            if status_response["Status"] not in source_value:
                                temp_source_value=str(source_value)+"-"+str(status_response["Status"])
                            create_new_queue(header_id,po_number,temp_source_value,is_rental,retry_count,server_detail,"NEW")

                        if str(status_response["Status"]) == "AISUCCESS":
                            status_response["Status"] = "COMPLETED"
                        error_flag = str(status_response["Status"])
                        if str(status_response["Status"]) != "COMPLETED":
                            output_details['ErrorMessage'] += (
                                f", {header_id}-{status_response['Status']}")

                    except Exception as e:
                        if not vflag:
                            vflag = True
                            tb = traceback.format_exc()
                            notify_ms_teams("ERROR - URGENT",
                                            str(e)+", "+str(tb),
                                            "404",
                                            DBEnvironment,
                                            "ListOfQueues : "+str(list_of_queues )+",API_Response :"
                                            +str(api_response),'SRDC',"True")
            else:
                print("queue items not needed to update...")

        else:
            output_details['ErrorMessage'] = f"NoRecords at any header id ({formatted_header_ids})"
            error_flag = "NORECORDS"
            print(output_details['ErrorMessage'])
            bulk_update_queue_status(error_flag,str(server_detail)+str(error_flag))
    else:
        output_details['ErrorMessage'] = (
            "NoRecords In Queues (REC_STAT_VAL = "
            f"'{queue_status}' and (SRC_NM = '{source_value}' or SRC_NM='{source_value}-RETRIED'))")
        error_flag = "NORECORDS"
        print(output_details['ErrorMessage'])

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
    print("Identifying Already Processed records from INVOICE DTL Table...")
    temp_sql_query = """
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
                            UPPER(
                                    REPLACE(
                                        REPLACE(
                                            REPLACE(
                                                LTRIM(RTRIM(ISNULL(MFR_NM, '')
                                                + ISNULL(MFR_PRT_NUM, '')
                                                + ISNULL(ITM_LDSC, ''))),
                                                ' ', ''       -- remove spaces
                                            ),
                                            CHAR(13), ''     -- remove carriage returns
                                        ),
                                        CHAR(10), ''         -- remove line feeds
                                    )
                                ) = UPPER(
                                    REPLACE(?, ' ', '')
                                )
                            AND IVCE_NUM = ?
                            AND IVCE_LNE_STAT IS NOT NULL
                            AND IVCE_LNE_STAT != ''
                            AND IVCE_HDR_ID !=  ?
                            ORDER BY IVCE_DTL_UID DESC
                        """

    processed_records_df = get_db_records_as_df(Azure_server, Azure_database, Azure_username,
                                               Azure_password, temp_sql_query,
                                               (match_keyword, invoice_number, hdr_id))

    if len(processed_records_df) > 0:
        parent_dtl_id = str(processed_records_df.loc[processed_records_df.index[0], 'IVCE_DTL_UID'])
        parent_stat = str(processed_records_df.loc[processed_records_df.index[0], 'IVCE_LNE_STAT'])
        print("Already processed : Parent DTL ID: " + parent_dtl_id)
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

def populate_queues(env,src_val,server_details,top_count,status):
    initialize_variable(env)
    temp_sql_query = f"""
                            WITH CTE AS (
                                    SELECT
                                        IVCE_HDR_UID,
                                        PRCH_ORDR_NUM,
                                        IVCE_NUM,
                                        TOT_IVCE_AMT,
                                        VNDR_ID,
                                        IS_RNTL_FLG = CASE WHEN RNTL_IND = 'Y'
                                                    THEN 'Y' ELSE 'N' END,
                                        REC_CRTD_DTTM,
                                        ROW_NUMBER() OVER (
                                            PARTITION BY
                                                IVCE_NUM,
                                                PRCH_ORDR_NUM,
                                                TOT_IVCE_AMT,
                                                VNDR_ID
                                            ORDER BY
                                                REC_CRTD_DTTM DESC
                                        ) AS rn
                                    FROM
                                        [RPAO].[IVCE_HDR] H WITH(NOLOCK)
                                    WHERE
                                        PSPND_STAT_TYP = 'False'
                                        AND IVCE_HLD_STAT_CD = 'False'
                                        AND RJCN_STAT_TYP = 'False'
                                        AND NOT EXISTS (
                                            SELECT 1
                                            FROM [RPAO].[SPND_RPT_MSTR] S WITH(NOLOCK)
                                            WHERE
                                                S.IVCE_HDR_ID = IVCE_HDR_UID
                                                AND (S.REC_STAT_VAL like 'NEW%'
													OR (S.REC_STAT_VAL = 'COMPLETED'
														AND S.REC_UPDD_BY_ID = 'PY-SRDC-HIST'
														)
													OR (S.REC_STAT_VAL = 'NORECORDS'
														AND S.REC_UPDD_BY_ID = 'PY-SRDC-HIST'
														)
													OR (REC_STAT_VAL = 'AI-PENDING'
														AND S.REC_UPDD_BY_ID = 'PY-SRDC-HIST'
														)
                                                    OR (REC_STAT_VAL = 'INPROGRESS'
														AND S.REC_UPDD_BY_ID = 'PY-SRDC-HIST'
														)
													)
                                        )
                                        AND Convert(Date, H.REC_CRTD_DTTM ) >= '2025-01-06'
                                        AND Convert(Date, H.REC_CRTD_DTTM ) <= '2025-01-10'
                                )
                                SELECT DISTINCT TOP({top_count})
                                    IVCE_HDR_UID,
                                    PRCH_ORDR_NUM,
                                    IS_RNTL_FLG,
                                    REC_CRTD_DTTM,rn
                                FROM CTE
                                WHERE rn = 1
                                ORDER BY IVCE_HDR_UID DESC;
                        """ # nosec

    new_records_df = get_db_records_as_df(Azure_server, Azure_database,
                                         Azure_username, Azure_password, temp_sql_query)
    if len(new_records_df) > 0:
        for index, row in new_records_df.iterrows():
            create_new_queue(str(row['IVCE_HDR_UID']),str(row['PRCH_ORDR_NUM']),src_val,str(row['IS_RNTL_FLG']),0,server_details,status)
