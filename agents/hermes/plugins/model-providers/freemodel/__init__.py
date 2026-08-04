"""FreeModel Gateway provider profile.

FreeModel is a model router that connects to 34+ platforms with a single API key.
It automatically routes tasks to the best model based on task type and benchmark scores.
"""

from providers import register_provider
from providers.base import ProviderProfile

freemodel = ProviderProfile(
    name="freemodel",
    aliases=("fm", "leyijian", "freemodel-gateway"),
    display_name="FreeModel",
    description="FreeModel Gateway - 34+ platforms, one key, auto-routing",
    signup_url="https://model.leyijian.com",
    env_vars=("FREEMODEL_API_KEY", "FREEMODEL_BASE_URL"),
    base_url="https://model.leyijian.com/v1",
    default_aux_model="deepseek-chat",
    fallback_models=(
        "deepseek-chat",
        "qwen3.7-max",
        "glm-5.2",
        "deepseek-v4-pro",
    ),
)

register_provider(freemodel)
