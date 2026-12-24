"""The small HTMX forms that open inside a list, such as "Add a link"."""

from django.shortcuts import render


def render_inline_form(request, template, context):
    """
    Show an inline form, empty or with its errors.

    The form's own target is the list around it, which is right for a saved
    change: the new list replaces the old. With errors the form must replace
    only itself, or the list disappears and there is nothing left to send to.
    The template marks its outer element with data-inline-form.
    """
    response = render(request, template, context)
    if request.method == "POST":
        response["HX-Retarget"] = "closest [data-inline-form]"
        response["HX-Reswap"] = "outerHTML"
    return response
