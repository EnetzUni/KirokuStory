from django.apps import AppConfig


class CampaignmanagerConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'CampaignManager'

    def ready(self):
        from . import notifications  # noqa: F401  (its signal: the unread notices on logging in)
