"""
URL configuration for spend_report_dc project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.urls import path
from hist_srdc_app import views as hist_view
from srdc_app import views as srdc_view

urlpatterns = [
            path('ExecuteMFRCleanupEngineAI/', srdc_view.execute_mfr_cleanup_engine_ai,
                 name='ExecuteMFRCleanupEngineAI'),
            path('HistRunCleanupEngineAI/', hist_view.hist_run_cleanup_engine_ai,
                 name='HistRunCleanupEngineAI'),
]
