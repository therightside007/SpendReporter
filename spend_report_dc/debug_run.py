from rest_framework.test import APIRequestFactory
from srdc_app import views as srdc_view
import json
 
def run_debug():
    factory = APIRequestFactory()
 
    payload = {
        "Environment": "DEV",
        "TOP_COUNT": "2",
        "QueueStatus": "NEW_97621",
        "SourceValue": "DISPATCHER",
        "MaxRetryCount": 3,
        "ServerDetail": "AI-SERVER1",
        "IsQueueDispatcher": "true"   # ✅ REQUIRED
    }
 
    request = factory.post(
        "/execute/",
        data=json.dumps(payload),
        content_type="application/json"
    )
 
    response = srdc_view.execute_mfr_cleanup_engine_ai(request)


    print(response)
    payload2 = {
        "Environment": "DEV",
        "TOP_COUNT": "2",
        "QueueStatus": "NEW_97621",
        "SourceValue": "DISPATCHER",
        "MaxRetryCount": 3,
        "ServerDetail": "AI-SERVER1",
        "IsQueueDispatcher": "false"   # ✅ REQUIRED
    }
    request = factory.post(
        "/execute/",
        data=json.dumps(payload2),
        content_type="application/json"
    )
 
    response = srdc_view.execute_mfr_cleanup_engine_ai(request)
    print(response)


# old code directly calling funcion
# from srdc_app.ai_manufacturer_cleanup_engine import populate_queues
# from srdc_app.ai_manufacturer_cleanup_engine import create_new_queue
# from srdc_app.ai_manufacturer_cleanup_engine import process_queue_items
# from srdc_app import views as srdc_view
# # in new terminal need to execute python manage.py shell
# #from srdc_app.debug_run import run_debug
#from debug_run import run_debug

# #run_debug()
# def run_debug():

#     request =       {
#   "Environment": "DEV",
#   "TOP_COUNT": "2",
#   "QueueStatus": "NEW_97660",
#   "SourceValue": "DISPATCHER",
#   "MaxRetryCount": 3,
#   "ServerDetail": "AI-SERVER1"
# }
#     # top_count="2"
#     # source_value = "DISPATCHER"
#     # server_detail ="AI-SERVER1"
#     # queue_status= "NEW_97660",
#     # max_retry_count =3

    
#     result = srdc_view.execute_mfr_cleanup_engine_ai(request)

#     # env = "DEV"
#     # top_count="2"
#     # source_value = "DISPATCHER"
#     # server_detail ="AI-SERVER1"
#     # queue_status= "NEW_97660",
#     # max_retry_count =3
#     # result = process_queue_items(env,top_count,max_retry_count,source_value,queue_status,server_detail)
#     # print("DEBUG RESULT:",result)

if __name__ =="__main__":
    run_debug