import json
from urllib.parse import urlencode

from django import template

register = template.Library()


@register.simple_tag
def searchable_options_json(items, value_field="slug", label_field="name", group_field=""):
    """
    Serialize an iterable to JSON for the searchable-select Alpine component.

    Accepts either model instances (uses ``getattr``) or pre-decorated
    dicts (uses ``.get``). Dict items may carry ``count`` and arbitrary
    extra fields (e.g. ``discipline`` for skill grouping); both flow
    through to the template so the dropdown can render them inline
    without polluting the chip label that gets shown after selection.
    """
    options = []
    for item in items:
        if isinstance(item, dict):
            value = item.get(value_field, item.get("value", ""))
            label = item.get(label_field, item.get("label", ""))
            count = item.get("count")
            group = item.get(group_field) if group_field else None
        else:
            value = getattr(item, value_field, "")
            label = getattr(item, label_field, str(item))
            count = None
            group = getattr(item, group_field, None) if group_field else None
        entry = {"value": str(value), "label": str(label)}
        if group:
            entry["label"] = f"{label} ({group})"
        if count is not None:
            entry["count"] = count
        options.append(entry)
    return json.dumps(options)


# These two build the JavaScript expression in an x-data attribute. They return
# plain text on purpose: the template escapes it for the attribute, and
# json.dumps() keeps every value a string, whatever it contains.

@register.simple_tag
def searchable_select_data(options_json, current_value="", current_label=""):
    """x-data for a searchable select. Use with ``as``, then print the result."""
    return (
        f"searchableSelect({{options: {options_json}, "
        f"selectedValue: {json.dumps(str(current_value or ''))}, "
        f"selectedLabel: {json.dumps(str(current_label or ''))}}})"
    )


@register.simple_tag
def multi_select_data(options_json, selected_values_json="[]"):
    """x-data for a multi-select. Use with ``as``, then print the result."""
    return (
        f"multiSelect({{allOptions: {options_json}, "
        f"selectedValues: {selected_values_json}}})"
    )


@register.simple_tag(takes_context=True)
def url_without_param(context, base_url, exclude_param):
    """
    Build a URL with all current GET params except the excluded one. The page
    number goes too: it belongs to the old, shorter list.
    """
    request = context.get("request")
    if not request:
        return base_url
    params = {k: v for k, v in request.GET.items() if k not in (exclude_param, "page") and v}
    if params:
        return f"{base_url}?{urlencode(params)}"
    return base_url


@register.simple_tag(takes_context=True)
def url_with_param(context, base_url, name, value):
    """The same filters with one of them set to ``value``, from the first page."""
    params = {k: v for k, v in context["request"].GET.items() if k not in (name, "page") and v}
    return f"{base_url}?{urlencode({**params, name: value})}"


@register.simple_tag(takes_context=True)
def page_url(context, number):
    """This page's address with its filters, at another page number."""
    request = context["request"]
    params = request.GET.copy()
    params["page"] = number
    return f"{request.path}?{params.urlencode()}"
