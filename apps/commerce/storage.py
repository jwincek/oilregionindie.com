"""
Where paid files are kept. Nothing here may be publicly reachable: buyers
get files from the download views, which check the purchase first.
"""

from django.core.files.storage import FileSystemStorage, storages
from django.urls import NoReverseMatch, reverse


def paid_file_storage():
    """STORAGES["paid_files"], looked up late so settings can choose it."""
    return storages["paid_files"]


class PaidFileSystemStorage(FileSystemStorage):
    """
    Local disk, under MEDIA_ROOT. nginx refuses /media/commerce/downloads/,
    so link to the view that only the seller and staff can open.
    """

    def url(self, name):
        try:
            return reverse("commerce:product_file", args=[name])
        except NoReverseMatch:  # FEATURE_COMMERCE is off
            return ""
