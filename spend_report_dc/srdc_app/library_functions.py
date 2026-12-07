"""
*********************************
This "code" is considered 'trade secret' and confidential and
not to be shared with any third party without prior consent from Archkey VP of IT.

*********************************
"""


import csv
import json
import logging
import os
import re
import socket
import time
from collections import defaultdict
from datetime import datetime
from databricks import sql as dbxsql

import pandas as pd
import pyodbc
import requests
from dotenv import load_dotenv
from spend_report_dc.config import Config

load_dotenv()

def write_tracing_logs(columns,data,filename):
    try:
        file_name = f"logs/{filename}.csv"
        file_exists = os.path.isfile(file_name)
        with open(file_name, mode='a+', newline='' ,encoding='utf-8') as file:
            writer = csv.writer(file)
            if not file_exists:
                writer.writerow(columns)
            writer.writerow(data)
    except Exception:
        logging.exception(f"Error writing to {filename}.csv")
        pass

def get_db_records_as_df(server,database,username,password,sql_query, params=None):

    # print("DB Records started")
    """

    """

    driver = '{ODBC Driver 17 for SQL Server}'
    conn = pyodbc.connect('DRIVER=' + driver +
                          ';SERVER=' + server +
                          ';PORT=1433;DATABASE=' + database +
                          ';UID=' + username +
                          ';PWD=' + password +
                          ';TrustServerCertificate=yes;'
                          )
    conn.timeout = 120
    cursor = conn.cursor()
    start_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    write_tracing_logs(['Server', 'Database','StartTime', 'SQL Query', 'EndTime'],
               [server,database,str(start_time), sql_query,"--"],
               "DBLog_"+datetime.now().strftime("%Y-%m-%d-%H")
               )
    try:
        if params:
            cursor.execute(sql_query, params)
        else:
            cursor.execute(sql_query)
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchall()
        time.sleep(0.1)
        result = [columns] + [list(row) for row in rows]
    except pyodbc.OperationalError as e:
        print("Query timed out error: "+str(e)+" | Query: "+sql_query)

    end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    write_tracing_logs(['Server', 'Database','StartTime', 'SQL Query', 'EndTime'],
               [server,database,"--", "",str(end_time)],
               "DBLog_"+datetime.now().strftime("%Y-%m-%d-%H")
               )

    cursor.close()
    conn.close()
    result = pd.DataFrame(result[1:], columns=result[0])
    # print("DB Records ended")
    return result

def set_db_records(server,database,username,password,sql_query, params=None):
    print(sql_query)
    driver = '{ODBC Driver 17 for SQL Server}'
    retry_count = 3
    for attempt in range(retry_count):
        # print("started")
        conn = None  # Initialize connection to None
        try:
            conn = pyodbc.connect(
                f'DRIVER={driver};SERVER={server};PORT=1433;DATABASE={database};'
                f'UID={username};PWD={password};TrustServerCertificate=yes;'
            )
            # print("started")
            conn.timeout = 60
            cursor = conn.cursor()
            if params:
                cursor.execute(sql_query, params)
            else:
                cursor.execute(sql_query)
            conn.commit()
            cursor.close()
            conn.close()
            return  # Success, exit function
        except pyodbc.Error as e:
            if conn:  # Ensure connection is closed before retrying
                conn.close()
            if "1205" in str(e):  # SQL Server Deadlock error code
                print(f"Deadlock detected, retrying {attempt + 1}/{retry_count}...")
                time.sleep(2)  # Wait before retrying
            else:
                raise  # Raise other errors immediately
    print(
        "Deadlock detected, Failed to execute query after multiple retries."+str(sql_query))

    raise Exception(
        "Deadlock detected, Failed to execute query after multiple retries."+str(sql_query))

# Execute Databricks query, Insert , Select, Update
def execute_dbx_query(databricks_host:str,databricks_token:str,databricks_http_path:str,databricks_warehouseid,temp_dbx_query:str,params=None,*,
                    timeout_seconds:int = 60,retry_count: int =3,backoff_seconds:float = 2.0,autocommit:bool = True,):
    last_err =None
   
    host = databricks_host.replace("https://", "")
    for attempt in range(1,retry_count+1):
        conn = None
        try:
            conn = dbxsql.connect(
                server_hostname=host,
                http_path = databricks_http_path,
                access_token=databricks_token,
                _request_timeout=timeout_seconds
 
            )
           
            conn.autocommit=autocommit
 
            with conn.cursor() as cursor:
                if params is not None:
                    cursor.execute(temp_dbx_query,params)
                else:
                    cursor.execute(temp_dbx_query)
                if not autocommit:
                    conn.commit()
            print(f"Databricks Query execution completed.")
            return True
        except Exception as e:
            last_err =e
            try:
                if conn:
                    if conn and not autocommit:
                        conn.rollback()
                    conn.close()
                    print(f"[databricks] DML succed on attempt {attempt}{retry_count}.")
 
            except Exception:
                pass
 
            if attempt< retry_count:
                sleep_s=backoff_seconds*(2**(attempt-1))
                print(f"Databricks DML failed (attempt {attempt}/{retry_count}):{e}\nRetrying in {sleep_s:.1f}s...")
                time.sleep(sleep_s)
            else:
                break
        finally:
                try:
                    if conn:
                        conn.close()
                except Exception:
                    pass
       
        raise Exception(f"Databricks execution failed {retry_count} attempts;{last_err}")

def create_dictionary(data):
    json_data = {str(int(key)): str(float(value)) for key, value in data}
    converted_dict = json.dumps(json_data)
    return converted_dict

def sanitize_filename(filename):
        # Replace invalid characters with an underscore
        return re.sub(r'[<>:"/\\|?*]', '-', filename)


def check_is_date(input_string):
    date_pattern = r"""
        \b
        (
            \d{4}[-/]\d{2}[-/]\d{2}  |  # YYYY-MM-DD or YYYY/MM/DD
            \d{2}[-/]\d{2}[-/]\d{4}  |  # DD-MM-YYYY or DD/MM/YYYY
            \d{2}/\d{2}/\d{2}        |  # MM/DD/YY
            \d{4}/\d{2}/\d{2}        |  # YYYY/MM/DD
            \d{2}[-/]\d{2}[-/]\d{2}  |   # DD-MM-YY or DD/MM/YY
        )\b"""

    date_regex = re.compile(date_pattern, re.VERBOSE)


    match = date_regex.search(input_string)
    if match:
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%m/%d/%Y", "%Y/%m/%d",
                    "%d/%m/%y", "%Y-%m-%d", "%d-%m-%y"):
            try:
                return "Null"  # Return None (null) if a valid date is found
            except ValueError:
                continue

    return input_string
# print(check_is_date(" 2160-60-00"))

def trim_leading_zeros(input_string):
    # Check if the input is a string
    if isinstance(input_string, str):
        # Remove leading zeros
        return input_string.lstrip('0')
    return input_string

def df_to_dict(df, columns):
    key_value_data = []
    for _, row in df[columns].iterrows():
        row_dict = row.to_dict()
        key_value_data.append(row_dict)
    # records = eval(key_value_data)
    grouped_data = defaultdict(list)
    for record in key_value_data:
        for key, value in record.items():
            grouped_data[key].append(value)
    result = ", ".join(
        [f"{key}: {', '.join(map(repr, values))}" for key, values in grouped_data.items()])
    return result


def notify_ms_teams(status,error_msg,error_code,environment,additional_details,
                  process,is_notify_support_team):
    print("Notification started")
    json_response = {
        "Environment":environment,
        "Process": process,
        "VMName": str(socket.gethostname()),
        "Status":status,
        "NotifySupportTeam": is_notify_support_team,
        "ErrorCode":error_code,
        "ErrorMessage":error_msg,
        "AdditionalDetails": additional_details
    }

    flow_url = Config.FLOW_URL

    headers = {
                "Content-Type": "application/json"
            }
    requests.post(flow_url, json=json_response, headers=headers, timeout=Config.TIME_OUT_TIME)
    print("Notification Sent to the PA")
