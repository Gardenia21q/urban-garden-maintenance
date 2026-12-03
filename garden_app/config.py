"""Configuration profiles for the local application."""

PROFILES = {
    "development": {
        "DEBUG": False,
        "TEMPLATES_AUTO_RELOAD": True,
    },
    "acceptance": {
        "DEBUG": False,
        "TEMPLATES_AUTO_RELOAD": False,
    },
}
