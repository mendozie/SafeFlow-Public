"""PIC prototype URLs, deliberately absent from the default product URLconf."""

from django.urls import path

from bank.pic01 import check, prepare
from bank.urls import login, logout, session

urlpatterns = [
    path("api/research/pic01/prepare/", prepare),
    path("api/research/pic01/check/", check),
    path("api/login/", login),
    path("api/logout/", logout),
    path("api/session/", session),
]
