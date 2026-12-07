
import json
import threading
import traceback
from datetime import datetime

import requests
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from spend_report_dc.config import Config

from .ai_manufacturer_cleanup_engine import (
    clean_up_engine,
    create_new_queue,
    notify_ms_teams,
    populate_queues,
    process_queue_items,
    update_queue_status,
)
from .get_tax_rate_and_code import get_tax_rate_and_tax_code


def process_request_async(data):

    json_response = process_queue_items(data['Environment'],data['TOP_COUNT'],data['MaxRetryCount'],
                                     data['SourceValue'],data['QueueStatus'],data['ServerDetail'])
    notify_flag = "False"
    if str(json_response["Status"]) != "COMPLETED" and str(json_response["Status"]) != "NORECORDS":
        notify_flag = "True"
    notify_ms_teams(json_response["Status"],json_response['ErrorMessage'],
                    json_response["ErrorCode"],data['Environment'],
                    json_response["AdditionalDetails"],"SRDC",notify_flag)

@csrf_exempt
def execute_mfr_cleanup_engine_ai(request):
    try:
        if request.method == 'POST':
            environment = json.loads(request.body).get('Environment')
            source_value = json.loads(request.body).get('SourceValue')
            max_retry_count = json.loads(request.body).get('MaxRetryCount')
            server_detail = json.loads(request.body).get('ServerDetail')
            top_count = json.loads(request.body).get('TOP_COUNT')
            is_queue_dispatcher = json.loads(request.body).get('IsQueueDispatcher')
            queue_status = json.loads(request.body).get('QueueStatus')

            print(str(environment)+str(server_detail)+str(queue_status))

            if str(is_queue_dispatcher).lower() == "true":
                print("")
                populate_queues(environment,source_value,server_detail,top_count,queue_status)
                output_details = {
                    "Status": "Success"
                }
                return JsonResponse(output_details,safe=False)


            if max_retry_count == "" or max_retry_count is None:
                max_retry_count = 3
            else:
                max_retry_count = int(max_retry_count)
            output_details = {}
            invoice_details_df = []
            if source_value == "HEADER":
                po_number = json.loads(request.body).get('PoNumber')
                header_id = json.loads(request.body).get('HeaderID')
                retry_count = 0
                is_rental = json.loads(request.body).get('IsRental')
                queue_id = json.loads(request.body).get('QueueID')

                input_details = {
                                "HeaderID": header_id,
                                "PoNumber": po_number,
                                "DetailLogFileName":f"DetailLog_{datetime.now().strftime('%Y-%m-%d-%H')}",
                                "ProcessingLogTimeFileName":(
                                    f"PROCESSINGLOGTime_{datetime.now().strftime('%Y-%m-%d-%H')}"),
                                "PerfomanceTest_DTL_LOG": (
                                    f"PerfomanceTest_DTL_LOG_{datetime.now().strftime('%Y-%m-%d-%H')}"),
                                "PerfomanceTest_HDR_LOG": (
                                    f"PerfomanceTest_HDR_LOG_{datetime.now().strftime('%Y-%m-%d-%H')}")
                            }
                if header_id == "" or header_id is None:
                    raise ValueError("HeaderID is required")
                _ = update_queue_status("INPROGRESS",
                                        str(server_detail)+"",
                                        queue_id,
                                        retry_count,
                                        "",
                                        max_retry_count
                                        )
                output_details,ai_detail_id_list,out2,out3,duplicate_dtl_ids = clean_up_engine(
                                                                                    header_id,
                                                                                    po_number,
                                                                                    environment,
                                                                                    is_rental,source_value,
                                                                                    invoice_details_df,
                                                                                    input_details,[],False)

                output_details["Status"] = update_queue_status(output_details["Status"],
                                                             str(server_detail)+output_details["Comment"],
                                                             queue_id,retry_count,
                                                             output_details["ErrorMessage"],
                                                             max_retry_count)

                if output_details["Status"] == "RETRIED":
                    temp_source_value = source_value
                    if output_details["Status"] not in source_value:
                        temp_source_value = source_value+"-"+output_details["Status"]
                    create_new_queue(header_id,po_number,temp_source_value,is_rental,retry_count,server_detail,"NEW")

            else:
                top_count = json.loads(request.body).get('TOP_COUNT')
                queue_status = json.loads(request.body).get('QueueStatus')

                if (top_count == "" or top_count is None or queue_status == ""
                    or queue_status is None or source_value == "" or source_value is None
                    or environment == "" or environment is None):
                    output_details['StatusValue'] = "FAILED"
                    output_details['FileName'] = ""
                    output_details["ErrorMessage"] = (
                        "Any one of the input parameters are null "
                        "or none (TOP_COUNT,QueueStatus,SourceValue,Environment)")
                else:
                    data = {
                            "TOP_COUNT":top_count,
                            "Environment":environment,
                            "MaxRetryCount":max_retry_count,
                            "SourceValue":source_value,
                            "QueueStatus":queue_status,
                            "ServerDetail":server_detail
                            }

                    thread = threading.Thread(target=process_request_async, args=(data,))
                    thread.start()

                    # Return 202 response immediately

                    response = {
                            "StatusValue": "Success",
                            "FileName": "",
                            "ErrorMessage": "Request accepted and being processed."
                        }
                    return JsonResponse(response, status=202)

            flow_url = "https://prod-189.westus.logic.azure.com/workflows/809ef15ccdc74c7f82751c2edd0fc2a1/triggers/manual/paths/invoke/NotificationFlow?api-version=2016-06-01&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=vIWKZyspnvUdHKwHgQDwZVSqqwY2daQgWHykj0ypzaw"

            headers = {
                        "Content-Type": "application/json"
                    }
            response = requests.post(flow_url, json=output_details,
                                     headers=headers, timeout=Config.TIME_OUT_TIME)

            return JsonResponse(output_details,safe=False)
    except json.JSONDecodeError as e:
        error_msg = f"Invalid JSON format in request body: {str(e)}"
        traceback_msg = traceback.format_exc()
        return JsonResponse({"error": error_msg, "traceback": traceback_msg}, status=400)

    except Exception as e:
        error_msg = f"{str(e)}"
        traceback_msg = traceback.format_exc()
        return JsonResponse({"error": error_msg, "traceback": traceback_msg}, status=500)



@csrf_exempt
def get_tax_code_and_rate(request):
    try:
        if request.method == 'POST':
            environment = json.loads(request.body).get('Environment')
            com_num = json.loads(request.body).get('COM_NUM')
            div_num = json.loads(request.body).get('DIV_NUM')
            api_address = json.loads(request.body).get('API_Address')

            output_details = get_tax_rate_and_tax_code(environment,com_num,div_num,api_address)
            return JsonResponse(output_details,safe=False)
    except json.JSONDecodeError as e:
        error_msg = f"Invalid JSON format in request body: {str(e)}"
        traceback_msg = traceback.format_exc()
        return JsonResponse({"error": error_msg, "traceback": traceback_msg}, status=400)

    except Exception as e:
        error_msg = f"{str(e)}"
        traceback_msg = traceback.format_exc()
        return JsonResponse({"error": error_msg, "traceback": traceback_msg}, status=500)
