import pytest
from PySide6.QtCore import QUrl

from pdf_reme.presentation.update_downloader import is_github_download_url


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://github.com/o/r/releases/download/v1/x.exe", True),
        ("https://release-assets.githubusercontent.com/x?token=1", True),
        ("https://objects.githubusercontent.com/x", True),
        ("http://github.com/o/r", False),
        ("https://evilgithubusercontent.com/x", False),
        ("https://githubusercontent.com.evil.example/x", False),
        ("https://github.com.evil.example/x", False),
        ("https://github.com@evil.example/x", False),
        ("file:///C:/x.exe", False),
    ],
)
def test_only_github_https_addresses_are_allowed(url, allowed):
    assert is_github_download_url(QUrl(url)) is allowed
