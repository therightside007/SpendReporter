import time

import pandas as pd
import pyodbc
import requests
from azure.identity import ClientSecretCredential
from azure.keyvault.secrets import SecretClient
from spend_report_dc.config import Config


def get_db_records_as_df(server,database,username,password,sql_query,params=None):
    driver = '{ODBC Driver 17 for SQL Server}'
    conn = pyodbc.connect('DRIVER=' + driver +
                          ';SERVER=' + server +
                          ';PORT=1433;DATABASE=' + database +
                          ';UID=' + username +
                          ';PWD=' + password +
                          ';TrustServerCertificate=yes;'
                          )
    conn.timeout = 60
    cursor = conn.cursor()

    try:
        if params:
            cursor.execute(sql_query,params)
        else:
            cursor.execute(sql_query)
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchall()
        time.sleep(0.1)
        result = [columns] + [list(row) for row in rows]
    except pyodbc.OperationalError as e:
        print("Query timed out error: "+str(e)+" | Query: "+sql_query)
    cursor.close()
    conn.close()
    result = pd.DataFrame(result[1:], columns=result[0])
    return result



def initialize_variable(environment):
    tenant_id = Config.AZURE_TENANT_ID
    client_id = Config.AZURE_CLIENT_ID
    client_secret = Config.AZURE_CLIENT_SECRET

    key_vault_name = "AKS-KV-RPA-PA-"+str(environment).upper()
    key_vault_url = f"https://{key_vault_name}.vault.azure.net/"

    credential = ClientSecretCredential(
        tenant_id=tenant_id,
        client_id=client_id,
        client_secret=client_secret
    )
    client = SecretClient(vault_url=key_vault_url, credential=credential)
    def get_secret(secret_name):
        try:
            retrieved_secret = client.get_secret(secret_name)
            # print(f"Secret '{secret_name}' UserName: {str(retrieved_secret.
            # properties.content_type).split('|')[1]} Pass: {retrieved_secret.value}")
            return retrieved_secret
        except Exception as e:
            raise ValueError(f"An error occurred while fetching credential: {str(e)}")



    global CMS_server
    global CMS_database
    global CMS_username
    global CMS_password
    secret_name = Config.AZURE_DATABASE_DWH_SECRET

    cred = get_secret(secret_name)
    CMS_database = str(cred.properties.content_type).split('|')[2]
    CMS_server = str(cred.properties.content_type).split('|')[0]
    CMS_username = str(cred.properties.content_type).split('|')[1]
    CMS_password = cred.value

def get_db_tax_rate(tax_percentage,company_number,division_number):
    temp_sql_query = """
                            SELECT
                                (SLSTPC + TAXPCT + CNTYTAXPCT) AS TX_PERC_VAL,
                                LOCALTAXCODE AS LCL_TX_CD,
                                STETAXCDE AS ST_TX_CD
                            FROM
                                ERSH.SLTTXAP
                            WHERE
                                (SLSTPC + TAXPCT + CNTYTAXPCT) = ?
                                AND COMPANYNUMBER = ?
                                AND DIVISIONNUMBER = ?
                            ORDER BY
                                STETAXCDE DESC;
                        """
    nearest_tax_codes = get_db_records_as_df(CMS_server, CMS_database, CMS_username,
                                           CMS_password, temp_sql_query,
                                           (tax_percentage,company_number,division_number))
    return nearest_tax_codes

def get_perc_from_api(address):
    tax_sales = 0
    detailed_error_message = ""
    error_message = ""
    api_key = 'LOUdCiPnE0tc7D81'

    api_url = 'https://api.zip-tax.com/request/v40?key='
    # ADDRESS = ADDRESS.lower()  # Convert to lowercase
    # ADDRESS = re.sub(r'\s+', ' ', ADDRESS).strip()  # Remove extra spaces
    # ADDRESS = re.sub(r'[^\w\s]', '', ADDRESS)  # Remove punctuation
    base_url = f"{api_url}{api_key}&address={address}"
    print(base_url)

    try:
        response = requests.get(base_url, timeout=Config.TIME_OUT_TIME)
        response.raise_for_status()
        data = response.json()

        if data.get('rCode') == 100:
            tax_sales = data['results'][0].get('taxSales', 0)

            decimal_value=tax_sales*100
            tax_sales = round(float(decimal_value), 3)
        elif data.get('rCode') == 110:
            error_message = "Unable to find a match for - ADDRESS."+str(address)
            detailed_error_message = data
        else:
            error_message = "While trying to get tax rate from API got an unexpected error."
            detailed_error_message = data

    except requests.exceptions.HTTPError as http_err:
        error_message = "While trying to get tax rate from API got an unexpected error."
        detailed_error_message = http_err
    except Exception as err:
        error_message = "While trying to get tax rate from API got an unexpected error."
        detailed_error_message = err
    return tax_sales,error_message,detailed_error_message

def get_tax_rate_and_tax_code(env,com_num,div_num,address):
    response = {}
    print("check")
    initialize_variable(env)
    tax_sales,error_message,detailed_error_message = get_perc_from_api(address)
    print(tax_sales)
    if error_message =="":

        tax_records = get_db_tax_rate(tax_sales,com_num,div_num)
        if len(tax_records) >0:
            response["TaxRate"] = str(tax_records.loc[tax_records.index[0], 'TX_PERC_VAL'])
            response["TaxCode"] = (str(tax_records.loc[tax_records.index[0], 'ST_TX_CD'])
                                   +"."+str(tax_records.loc[tax_records.index[0], 'LCL_TX_CD']))
            response["ErrorMessage"] = ""
            response["DetailedErrorMessage"] = ""
        else:
            response["TaxRate"] = ""
            response["TaxCode"] = ""
            response["ErrorMessage"] = (
                "The combination of tax percentage and company division "
                "doesn't match with any records in ECMS DB")
            response["DetailedErrorMessage"] = ""
    else:
        response["TaxRate"] = ""
        response["TaxCode"] = ""
        response["ErrorMessage"] = error_message
        response["DetailedErrorMessage"] = str(detailed_error_message)
    return response
