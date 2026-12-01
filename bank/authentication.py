from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import APIException


class SessionActorChanged(APIException):
    status_code = 409
    default_detail = "session_actor_changed"


class ActorBoundSessionAuthentication(SessionAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result:
            expected = request.headers.get("X-SafeFlow-Actor")
            if expected is not None and expected != str(result[0].pk):
                raise SessionActorChanged()
        return result
