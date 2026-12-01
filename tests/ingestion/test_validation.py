"""Upload validation: type and size."""

import io

import pytest
from fastapi import UploadFile

from application.services import DataService
from shared.exceptions import InvalidFileError


def upload(name="a.txt", content_type="text/plain", size=10):
    file = UploadFile(filename=name, file=io.BytesIO(b"x" * size), headers={"content-type": content_type})
    file.size = size
    return file


@pytest.fixture
def controller():
    return DataService()


def test_a_plain_text_upload_is_accepted(controller):
    controller.validate_file(upload())


def test_a_pdf_upload_is_accepted(controller):
    controller.validate_file(upload(name="a.pdf", content_type="application/pdf"))


def test_a_markdown_upload_is_accepted(controller):
    controller.validate_file(upload(name="a.md", content_type="text/markdown"))


def test_an_xlsx_upload_is_accepted(controller):
    controller.validate_file(
        upload(
            name="report.xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    )


@pytest.mark.parametrize(
    "content_type",
    [
        "image/png",
    ],
)
def test_an_unsupported_type_is_rejected(controller, content_type):
    with pytest.raises(InvalidFileError):
        controller.validate_file(upload(content_type=content_type))


def test_an_oversized_upload_is_rejected(controller):
    too_big = controller.settings.MAX_FILE_SIZE + 1

    with pytest.raises(InvalidFileError):
        controller.validate_file(upload(size=too_big))


def test_an_unknown_size_is_allowed_through(controller):
    """Starlette leaves .size None for a streamed upload; the read loop is the
    real backstop there."""
    file = upload()
    file.size = None

    controller.validate_file(file)


def test_a_charset_parameter_does_not_make_a_permitted_type_invalid(controller):
    controller.validate_file(upload(content_type="text/plain; charset=utf-8"))


@pytest.mark.parametrize(
    "name, content_type",
    [
        ("report.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("deck.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
        ("book.epub", "application/epub+zip"),
        ("page.html", "text/html"),
    ],
)
def test_the_converted_formats_are_accepted(controller, name, content_type):
    controller.validate_file(upload(name=name, content_type=content_type))


@pytest.mark.parametrize("claimed", ["", "application/octet-stream"])
def test_a_type_the_browser_did_not_know_comes_from_the_extension(controller, claimed):
    controller.validate_file(upload(name="book.epub", content_type=claimed))
    assert DataService.content_type_of("book.epub", claimed) == "application/epub+zip"


def test_a_specific_claim_is_not_overridden_by_the_extension():
    assert DataService.content_type_of("photo.epub", "image/png") == "image/png"


def test_an_unknown_extension_with_no_type_is_still_refused(controller):
    with pytest.raises(InvalidFileError):
        controller.validate_file(upload(name="thing.xyz", content_type="application/octet-stream"))
