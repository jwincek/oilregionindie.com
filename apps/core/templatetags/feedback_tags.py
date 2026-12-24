from django import template

from apps.core.forms import FeedbackForm

register = template.Library()


@register.simple_tag(takes_context=True)
def feedback_form(context):
    """An empty feedback form, for pages whose view doesn't provide one."""
    return FeedbackForm(user=getattr(context.get("request"), "user", None))
