from django.apps import AppConfig


class BankConfig(AppConfig):
    name = "bank"

    def import_models(self):
        super().import_models()
        # The financial projector binds models.py to its archived SHA-256.
        from bank import auth_limits  # noqa: F401
