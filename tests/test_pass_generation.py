import base64
import hashlib
import json
import subprocess
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from pydantic import ValidationError

from app.main import (
    DEFAULT_CHECK_IN_INSTRUCTIONS,
    ContactRequest,
    ExternalCheckInRequest,
    _sign_manifest,
    build_external_check_in_pkpass,
    build_pkpass,
    create_external_check_in_pass,
)


class PassGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.contact = ContactRequest(
            givenName="Ada",
            surname="Lovelace",
            academicDegree="PhD",
            company="Analytical Engines",
            jobPosition="Researcher",
            email="ada@example.org",
            phoneNumber="+1 555 0100",
            department="Computing",
            street="1 Main St",
            postalCode="SW1A 1AA",
            city="London",
            country="UK",
        )

    @patch.dict(
        "os.environ",
        {"PKPASS_SIGNING_MODE": "unsigned", "COMPANY_LOGO_PATH": ""},
    )
    def test_unsigned_package_contains_contact_data_and_qr(self) -> None:
        contents = build_pkpass(self.contact)
        with zipfile.ZipFile(BytesIO(contents)) as package:
            self.assertEqual(
                set(package.namelist()),
                {"pass.json", "icon.png", "icon@2x.png", "qr.png"},
            )
            pass_data = json.loads(package.read("pass.json"))
            serialized_pass = json.dumps(pass_data)
            for value in (
                "PhD Ada Lovelace",
                "Researcher",
                "ada@example.org",
                "+1 555 0100",
                "1 Main St",
                "SW1A 1AA London",
            ):
                self.assertIn(value, serialized_pass)
            self.assertNotIn("Computing", serialized_pass)
            self.assertEqual(
                pass_data["barcodes"][0]["format"],
                "PKBarcodeFormatQR",
            )
            self.assertIn("BEGIN:VCARD", pass_data["barcodes"][0]["message"])
            self.assertIn("TITLE:Researcher\r\n", pass_data["barcodes"][0]["message"])
            for section, label in (
                ("secondaryFields", "POSITION"),
                ("backFields", "Job Position"),
            ):
                self.assertIn(
                    {"key": "position", "label": label, "value": "Researcher"},
                    pass_data["generic"][section],
                )
            self.assertGreater(len(package.read("qr.png")), 0)

    @patch.dict(
        "os.environ",
        {"PKPASS_SIGNING_MODE": "unsigned", "COMPANY_LOGO_PATH": ""},
    )
    def test_external_check_in_pass_generates_guid_and_default_instructions(self) -> None:
        request = ExternalCheckInRequest()
        contents = build_external_check_in_pkpass(request)

        with zipfile.ZipFile(BytesIO(contents)) as package:
                pass_data = json.loads(package.read("pass.json"))
                barcode = pass_data["barcodes"][0]
                guid = barcode["message"]

                self.assertRegex(guid, r"^[A-Za-z0-9]{32}$")
                self.assertEqual(barcode["format"], "PKBarcodeFormatQR")
                self.assertEqual(barcode["altText"], guid)
                self.assertIn(
                    DEFAULT_CHECK_IN_INSTRUCTIONS,
                    json.dumps(pass_data),
                )
                self.assertIn(
                    {"key": "guid", "label": "GUID", "value": guid},
                    pass_data["generic"]["backFields"],
                )
                self.assertGreater(len(package.read("qr.png")), 0)

    @patch.dict(
        "os.environ",
        {"PKPASS_SIGNING_MODE": "unsigned", "COMPANY_LOGO_PATH": ""},
    )
    def test_external_check_in_pass_uses_supplied_guid_and_instructions(self) -> None:
        request = ExternalCheckInRequest(
                guid="AB12CD34EF56",
                instructions="Present this pass at the reception desk.",
        )
        contents = build_external_check_in_pkpass(request)

        with zipfile.ZipFile(BytesIO(contents)) as package:
                pass_data = json.loads(package.read("pass.json"))
                barcode = pass_data["barcodes"][0]

                self.assertEqual(barcode["message"], "AB12CD34EF56")
                self.assertEqual(barcode["altText"], "AB12CD34EF56")
                serialized_pass = json.dumps(pass_data)
                self.assertIn("Present this pass at the reception desk.", serialized_pass)

    def test_external_check_in_has_independent_branding_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            contact_logo_path = Path(temp_dir) / "contact-logo.png"
            check_in_logo_path = Path(temp_dir) / "check-in-logo.png"
            Image.new("RGB", (240, 60), "red").save(contact_logo_path)
            Image.new("RGB", (240, 60), "blue").save(check_in_logo_path)

            environment = {
                "PKPASS_SIGNING_MODE": "unsigned",
                "COMPANY_LOGO_PATH": str(contact_logo_path),
                "CHECK_IN_COMPANY_LOGO_PATH": str(check_in_logo_path),
                "PKPASS_FOREGROUND_COLOR": "#123456",
                "PKPASS_BACKGROUND_COLOR": "#abcdef",
                "PKPASS_LABEL_COLOR": "#111111",
                "CHECK_IN_PKPASS_FOREGROUND_COLOR": "#654321",
                "CHECK_IN_PKPASS_BACKGROUND_COLOR": "#fedcba",
                "CHECK_IN_PKPASS_LABEL_COLOR": "#222222",
                "ICON_BACKGROUND_COLOR": "#333333",
                "ICON_FOREGROUND_COLOR": "#444444",
                "CHECK_IN_ICON_BACKGROUND_COLOR": "#555555",
                "CHECK_IN_ICON_FOREGROUND_COLOR": "#666666",
                "QR_FOREGROUND_COLOR": "#777777",
                "QR_BACKGROUND_COLOR": "#888888",
                "CHECK_IN_QR_FOREGROUND_COLOR": "#999999",
                "CHECK_IN_QR_BACKGROUND_COLOR": "#aaaaaa",
            }
            with patch.dict("os.environ", environment, clear=True):
                contact_contents = build_pkpass(self.contact)
                check_in_contents = build_external_check_in_pkpass(
                    ExternalCheckInRequest(guid="BRANDING123")
                )

        with zipfile.ZipFile(BytesIO(contact_contents)) as package:
            contact_pass = json.loads(package.read("pass.json"))
            with Image.open(BytesIO(package.read("icon@2x.png"))) as icon:
                self.assertEqual(icon.getpixel((0, 0)), (51, 51, 51))
            with Image.open(BytesIO(package.read("logo.png"))) as logo:
                self.assertEqual(logo.getpixel((0, 0))[:3], (255, 0, 0))

        with zipfile.ZipFile(BytesIO(check_in_contents)) as package:
            check_in_pass = json.loads(package.read("pass.json"))
            with Image.open(BytesIO(package.read("icon@2x.png"))) as icon:
                self.assertEqual(icon.getpixel((0, 0)), (85, 85, 85))
            with Image.open(BytesIO(package.read("logo.png"))) as logo:
                self.assertEqual(logo.getpixel((0, 0))[:3], (0, 0, 255))
            with Image.open(BytesIO(package.read("qr.png"))) as qr:
                colors = set(qr.get_flattened_data())
                self.assertIn((153, 153, 153), colors)
                self.assertIn((170, 170, 170), colors)

        self.assertEqual(contact_pass["foregroundColor"], "rgb(18, 52, 86)")
        self.assertEqual(contact_pass["backgroundColor"], "rgb(171, 205, 239)")
        self.assertEqual(check_in_pass["foregroundColor"], "rgb(101, 67, 33)")
        self.assertEqual(check_in_pass["backgroundColor"], "rgb(254, 220, 186)")
        self.assertEqual(check_in_pass["labelColor"], "rgb(34, 34, 34)")

    def test_external_check_in_branding_falls_back_to_existing_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            logo_path = Path(temp_dir) / "fallback-logo.png"
            Image.new("RGB", (240, 60), "green").save(logo_path)
            environment = {
                "PKPASS_SIGNING_MODE": "unsigned",
                "COMPANY_LOGO_PATH": str(logo_path),
                "PKPASS_FOREGROUND_COLOR": "#123456",
                "PKPASS_BACKGROUND_COLOR": "#abcdef",
                "PKPASS_LABEL_COLOR": "#fedcba",
                "ICON_BACKGROUND_COLOR": "#112233",
                "ICON_FOREGROUND_COLOR": "#445566",
                "QR_FOREGROUND_COLOR": "#778899",
                "QR_BACKGROUND_COLOR": "#aabbcc",
            }
            with patch.dict("os.environ", environment, clear=True):
                contents = build_external_check_in_pkpass(
                    ExternalCheckInRequest(guid="FALLBACK123")
                )

        with zipfile.ZipFile(BytesIO(contents)) as package:
            pass_data = json.loads(package.read("pass.json"))
            with Image.open(BytesIO(package.read("icon@2x.png"))) as icon:
                self.assertEqual(icon.getpixel((0, 0)), (17, 34, 51))
            with Image.open(BytesIO(package.read("logo.png"))) as logo:
                self.assertEqual(logo.getpixel((0, 0))[:3], (0, 128, 0))
            with Image.open(BytesIO(package.read("qr.png"))) as qr:
                colors = set(qr.get_flattened_data())
                self.assertIn((119, 136, 153), colors)
                self.assertIn((170, 187, 204), colors)

        self.assertEqual(pass_data["foregroundColor"], "rgb(18, 52, 86)")
        self.assertEqual(pass_data["backgroundColor"], "rgb(171, 205, 239)")
        self.assertEqual(pass_data["labelColor"], "rgb(254, 220, 186)")

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "unsigned",
            "CHECK_IN_PKPASS_BACKGROUND_COLOR": "blue",
        },
        clear=True,
    )
    def test_invalid_check_in_configured_color_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "CHECK_IN_PKPASS_BACKGROUND_COLOR"):
            build_external_check_in_pkpass(ExternalCheckInRequest())

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "unsigned",
            "CHECK_IN_COMPANY_LOGO_PATH": "/missing/check-in-logo.png",
        },
        clear=True,
    )
    def test_invalid_check_in_company_logo_path_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "CHECK_IN_COMPANY_LOGO_PATH"):
            build_external_check_in_pkpass(ExternalCheckInRequest())

    def test_external_check_in_guid_validation(self) -> None:
        for guid in ("", " ", "ABC-123", "GUID with spaces"):
                with self.subTest(guid=guid), self.assertRaises(ValidationError):
                    ExternalCheckInRequest(guid=guid)

    def test_external_check_in_aliases_and_null_instructions(self) -> None:
        request = ExternalCheckInRequest.model_validate(
                {
                    "check_in_guid": "ZX90",
                    "check_in_instructions": None,
                }
        )
        self.assertEqual(request.guid, "ZX90")
        self.assertEqual(request.instructions, DEFAULT_CHECK_IN_INSTRUCTIONS)

    @patch.dict(
        "os.environ",
        {"PKPASS_SIGNING_MODE": "unsigned", "COMPANY_LOGO_PATH": ""},
    )
    def test_external_check_in_endpoint_response_contains_base64_pass_and_guid(
        self,
    ) -> None:
        response = create_external_check_in_pass(
                ExternalCheckInRequest(
                    guid="CHECKIN123",
                    instructions="Use this pass to enter.",
                )
        )

        contents = base64.b64decode(response.content_base64)
        with zipfile.ZipFile(BytesIO(contents)) as package:
                pass_data = json.loads(package.read("pass.json"))

        self.assertEqual(response.guid, "CHECKIN123")
        self.assertEqual(response.filename, "check-in.pkpass")
        self.assertEqual(response.content_type, "application/vnd.apple.pkpass")
        self.assertEqual(pass_data["barcodes"][0]["message"], "CHECKIN123")

    def test_external_check_in_pass_contains_configured_company_logo(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
                logo_path = Path(temp_dir) / "company-logo.png"
                Image.new("RGB", (240, 60), "red").save(logo_path)

                with patch.dict(
                    "os.environ",
                    {
                        "PKPASS_SIGNING_MODE": "unsigned",
                        "COMPANY_LOGO_PATH": str(logo_path),
                    },
                ):
                    contents = build_external_check_in_pkpass(
                        ExternalCheckInRequest(guid="LOGO123")
                    )

        with zipfile.ZipFile(BytesIO(contents)) as package:
                self.assertTrue(
                    {"logo.png", "logo@2x.png", "logo@3x.png"}.issubset(
                        package.namelist()
                    )
                )

    @patch.dict("os.environ", {"PKPASS_SIGNING_MODE": "unsigned"})
    def test_omitted_job_position_is_not_in_pass_or_vcard(self) -> None:
        payload = self.contact.model_dump(exclude={"job_position", "show_job_position"})
        for extra in (
            {},
            {"jobPosition": None},
            {"showJobPosition": True},
            {"showJobPosition": False},
        ):
            with self.subTest(extra=extra):
                contact = ContactRequest.model_validate({**payload, **extra})
                with zipfile.ZipFile(BytesIO(build_pkpass(contact))) as package:
                    pass_data = json.loads(package.read("pass.json"))

                for fields in pass_data["generic"].values():
                    self.assertNotIn("position", [field["key"] for field in fields])
                self.assertNotIn("\r\nTITLE:", pass_data["barcodes"][0]["message"])
                self.assertIn("ADR;TYPE=WORK:", pass_data["barcodes"][0]["message"])

    @patch.dict(
        "os.environ",
        {"PKPASS_SIGNING_MODE": "unsigned", "ORGANIZATION_NAME": "Acme"},
    )
    def test_omitted_company_uses_apple_organization_name(self) -> None:
        contact = ContactRequest.model_validate(
            self.contact.model_dump(exclude={"company"})
        )
        with zipfile.ZipFile(BytesIO(build_pkpass(contact))) as package:
            pass_data = json.loads(package.read("pass.json"))

        self.assertIn("ORG:Acme\r\n", pass_data["barcodes"][0]["message"])

    @patch.dict("os.environ", {"PKPASS_SIGNING_MODE": "unsigned"})
    def test_job_position_display_toggle_only_affects_pass_fields(self) -> None:
        payload = self.contact.model_dump(exclude={"show_job_position"})
        cases = (
            ({}, True),
            ({"showJobPosition": True}, True),
            ({"showJobPosition": False}, False),
            ({"show_job_position": False}, False),
        )
        qr_images = []
        for options, visible in cases:
            with self.subTest(options=options):
                contact = ContactRequest.model_validate({**payload, **options})
                with zipfile.ZipFile(BytesIO(build_pkpass(contact))) as package:
                    pass_data = json.loads(package.read("pass.json"))
                    qr_images.append(package.read("qr.png"))
                for section in ("secondaryFields", "backFields"):
                    positions = [
                        field for field in pass_data["generic"][section]
                        if field["key"] == "position"
                    ]
                    self.assertEqual(len(positions), int(visible))
                    if visible:
                        self.assertEqual(positions[0]["value"], "Researcher")
                self.assertIn(
                    "\r\nTITLE:Researcher\r\n", pass_data["barcodes"][0]["message"]
                )
        self.assertTrue(all(image == qr_images[0] for image in qr_images))

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "unsigned",
            "COMPANY_HOMEPAGE": "https://acme.example",
        },
    )
    def test_position_layout_and_homepage_for_all_display_states(self) -> None:
        payload = self.contact.model_dump(exclude={"job_position", "show_job_position"})
        cases = (
            ({"jobPosition": "Researcher"}, True),
            ({"jobPosition": "Researcher", "showJobPosition": True}, True),
            ({"jobPosition": "Researcher", "showJobPosition": False}, False),
            ({"showJobPosition": True}, False),
            ({"showJobPosition": False}, False),
        )
        for options, visible in cases:
            with self.subTest(options=options):
                contact = ContactRequest.model_validate({**payload, **options})
                with zipfile.ZipFile(BytesIO(build_pkpass(contact))) as package:
                    pass_data = json.loads(package.read("pass.json"))
                fields = pass_data["generic"]
                secondary = [field["key"] for field in fields["secondaryFields"]]
                auxiliary = [field["key"] for field in fields["auxiliaryFields"]]
                back = [field["key"] for field in fields["backFields"]]
                if visible:
                    self.assertEqual(secondary, ["position"])
                    self.assertEqual(auxiliary, ["street", "city", "country"])
                    self.assertNotIn("homepage", back)
                else:
                    self.assertEqual(secondary, ["street", "city"])
                    self.assertEqual(auxiliary, ["country", "homepage"])
                    self.assertIn("homepage", back)
                self.assertIn(
                    "\r\nURL:https://acme.example\r\n",
                    pass_data["barcodes"][0]["message"],
                )
                if contact.job_position is not None:
                    self.assertIn(
                        "\r\nTITLE:Researcher\r\n",
                        pass_data["barcodes"][0]["message"],
                    )

    def test_job_position_display_toggle_requires_boolean(self) -> None:
        payload = self.contact.model_dump(exclude={"show_job_position"})
        for value in ("false", None, 1):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                ContactRequest.model_validate({**payload, "showJobPosition": value})

    def test_job_position_aliases_and_validation(self) -> None:
        payload = self.contact.model_dump(exclude={"job_position"})
        for alias in ("jobPosition", "job_position", "Job Position"):
            with self.subTest(alias=alias):
                contact = ContactRequest.model_validate({**payload, alias: "Researcher"})
                self.assertEqual(contact.job_position, "Researcher")
                with self.assertRaises(ValidationError):
                    ContactRequest.model_validate({**payload, alias: ""})
                with self.assertRaises(ValidationError):
                    ContactRequest.model_validate({**payload, alias: "a" * 257})
        self.assertIsNone(
            ContactRequest.model_validate({**payload, "jobPosition": None}).job_position
        )

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "unsigned",
            "ORGANIZATION_NAME": "Acme",
            "SHOW_DEPARTMENT": "true",
            "COMPANY_HOMEPAGE": "https://acme.example",
        },
    )
    def test_department_homepage_and_company_in_pass_and_vcard(self) -> None:
        with zipfile.ZipFile(BytesIO(build_pkpass(self.contact))) as package:
            pass_data = json.loads(package.read("pass.json"))
        serialized_pass = json.dumps(pass_data)
        self.assertIn("Computing", serialized_pass)
        self.assertIn("https://acme.example", serialized_pass)
        vcard = pass_data["barcodes"][0]["message"]
        self.assertIn("ORG:Analytical Engines;Computing", vcard)
        self.assertIn("URL:https://acme.example", vcard)
        self.assertIn("N:Lovelace;Ada;;PhD;", vcard)
        self.assertIn("FN:PhD Ada Lovelace", vcard)

    @patch.dict(
        "os.environ", {"PKPASS_SIGNING_MODE": "unsigned", "ORGANIZATION_NAME": "Acme"}
    )
    def test_na_degree_is_ignored(self) -> None:
        contact = self.contact.model_copy(update={"academic_degree": "N/A"})
        with zipfile.ZipFile(BytesIO(build_pkpass(contact))) as package:
            pass_data = json.loads(package.read("pass.json"))
        self.assertNotIn("N/A", json.dumps(pass_data))
        self.assertIn("FN:Ada Lovelace", pass_data["barcodes"][0]["message"])
        self.assertIn(
            "ORG:Analytical Engines\r\n", pass_data["barcodes"][0]["message"]
        )

    @patch.dict("os.environ", {"PKPASS_SIGNING_MODE": "unsigned"})
    def test_phone_number_is_optional_and_na_is_ignored(self) -> None:
        payload = self.contact.model_dump(exclude={"phone_number"})
        cases = (
            {},
            {"phoneNumber": None},
            {"phoneNumber": "N/A"},
            {"phone_number": "n/a"},
            {"Phone Number": " N/A "},
        )
        for extra in cases:
            with self.subTest(extra=extra):
                contact = ContactRequest.model_validate({**payload, **extra})
                self.assertIsNone(contact.phone_number)
                with zipfile.ZipFile(BytesIO(build_pkpass(contact))) as package:
                    pass_data = json.loads(package.read("pass.json"))
                self.assertNotIn("phone", pass_data["generic"]["backFields"])
                vcard = pass_data["barcodes"][0]["message"]
                self.assertNotIn("TEL;", vcard)
                self.assertNotIn("N/A", json.dumps(pass_data))

    def test_configured_colors_are_used_in_pass_icon_and_qr(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "PKPASS_SIGNING_MODE": "unsigned",
                "PKPASS_FOREGROUND_COLOR": "#123456",
                "PKPASS_BACKGROUND_COLOR": "abcdef",
                "PKPASS_LABEL_COLOR": "#fedcba",
                "ICON_BACKGROUND_COLOR": "#112233",
                "ICON_FOREGROUND_COLOR": "#445566",
                "QR_FOREGROUND_COLOR": "#778899",
                "QR_BACKGROUND_COLOR": "#aabbcc",
            },
        ):
            contents = build_pkpass(self.contact)

        with zipfile.ZipFile(BytesIO(contents)) as package:
            pass_data = json.loads(package.read("pass.json"))
            self.assertEqual(pass_data["foregroundColor"], "rgb(18, 52, 86)")
            self.assertEqual(pass_data["backgroundColor"], "rgb(171, 205, 239)")
            self.assertEqual(pass_data["labelColor"], "rgb(254, 220, 186)")
            with Image.open(BytesIO(package.read("icon@2x.png"))) as image:
                self.assertEqual(image.getpixel((0, 0)), (17, 34, 51))
            with Image.open(BytesIO(package.read("qr.png"))) as image:
                colors = set(image.get_flattened_data())
                self.assertIn((119, 136, 153), colors)
                self.assertIn((170, 187, 204), colors)

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "unsigned",
            "PKPASS_BACKGROUND_COLOR": "blue",
        },
    )
    def test_invalid_configured_color_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "PKPASS_BACKGROUND_COLOR"):
            build_pkpass(self.contact)

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "unsigned",
            "PASS_TYPE_IDENTIFIER": "",
            "TEAM_IDENTIFIER": "",
        },
    )
    def test_unsigned_package_has_nonempty_apple_identifiers(self) -> None:
        contents = build_pkpass(self.contact)
        with zipfile.ZipFile(BytesIO(contents)) as package:
            pass_data = json.loads(package.read("pass.json"))

        self.assertEqual(
            pass_data["passTypeIdentifier"],
            "pass.com.example.contact",
        )
        self.assertEqual(pass_data["teamIdentifier"], "TEAMID1234")

    def test_configured_company_logo_is_added_at_multiple_resolutions(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            logo_path = Path(temp_dir) / "company-logo.png"
            Image.new("RGB", (240, 60), "red").save(logo_path)

            with patch.dict(
                "os.environ",
                {
                    "PKPASS_SIGNING_MODE": "unsigned",
                    "COMPANY_LOGO_PATH": str(logo_path),
                },
            ):
                contents = build_pkpass(self.contact)

        with zipfile.ZipFile(BytesIO(contents)) as package:
            self.assertTrue(
                {"logo.png", "logo@2x.png", "logo@3x.png"}.issubset(
                    package.namelist()
                )
            )
            for name, expected_size in (
                ("logo.png", (160, 40)),
                ("logo@2x.png", (320, 80)),
                ("logo@3x.png", (480, 120)),
            ):
                with self.subTest(logo=name):
                    with Image.open(BytesIO(package.read(name))) as image:
                        self.assertEqual(image.size, expected_size)

    @patch.dict(
        "os.environ",
        {"PKPASS_SIGNING_MODE": "unsigned", "COMPANY_LOGO_PATH": ""},
    )
    def test_profile_picture_is_added_as_wallet_thumbnail_variants(self) -> None:
        image_bytes = BytesIO()
        Image.new("RGB", (120, 80), "purple").save(image_bytes, format="PNG")
        contact = ContactRequest(
            **self.contact.model_dump(exclude_none=True),
            profilePicture=base64.b64encode(image_bytes.getvalue()).decode("ascii"),
        )

        contents = build_pkpass(contact)

        with zipfile.ZipFile(BytesIO(contents)) as package:
            for name, expected_size in (
                ("thumbnail.png", (90, 90)),
                ("thumbnail@2x.png", (180, 180)),
                ("thumbnail@3x.png", (270, 270)),
            ):
                with self.subTest(thumbnail=name):
                    self.assertIn(name, package.namelist())
                    with Image.open(BytesIO(package.read(name))) as image:
                        self.assertEqual(image.size, expected_size)
                        self.assertEqual(image.getpixel((45, 45))[:3], (128, 0, 128))

    def test_invalid_profile_picture_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValidationError, "valid image"):
            ContactRequest(
                **self.contact.model_dump(exclude_none=True),
                profile_picture=base64.b64encode(b"not an image"),
            )

    def test_oversized_profile_picture_is_rejected(self) -> None:
        oversized_image = base64.b64encode(b"x" * 5_000_001)
        with self.assertRaisesRegex(ValidationError, "must not exceed 5 MB"):
            ContactRequest(
                **self.contact.model_dump(exclude_none=True),
                profile_picture=oversized_image,
            )

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "unsigned",
            "COMPANY_LOGO_PATH": "/missing/company-logo.png",
        },
    )
    def test_invalid_company_logo_path_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "COMPANY_LOGO_PATH"):
            build_pkpass(self.contact)

    @patch.dict("os.environ", {"PKPASS_SIGNING_MODE": "invalid"})
    def test_unknown_signing_mode_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_pkpass(self.contact)

    @patch.dict(
        "os.environ",
        {
            "PKPASS_SIGNING_MODE": "signed",
            "PASS_TYPE_IDENTIFIER": "pass.example.contact",
            "TEAM_IDENTIFIER": "TEAMID1234",
            "ORGANIZATION_NAME": "Acme",
            "COMPANY_LOGO_PATH": "",
        },
    )
    @patch("app.main._sign_manifest", return_value=b"signature")
    def test_signed_pass_manifest_uses_apple_sha1_format(
        self, _sign_manifest_mock
    ) -> None:
        contents = build_pkpass(self.contact)

        with zipfile.ZipFile(BytesIO(contents)) as package:
            manifest = json.loads(package.read("manifest.json"))
            for name in (
                "pass.json",
                "icon.png",
                "icon@2x.png",
                "qr.png",
            ):
                expected = hashlib.sha1(
                    package.read(name), usedforsecurity=False
                ).hexdigest()
                self.assertEqual(manifest[name], expected)
            self.assertEqual(package.read("signature"), b"signature")

    @patch.dict(
        "os.environ",
        {
            "PASS_CERTIFICATE_PATH": "/cert/pass.pem",
            "PASS_PRIVATE_KEY_PATH": "/cert/pass-key.pem",
            "APPLE_WWDR_CERTIFICATE_PATH": "/cert/wwdr.pem",
        },
    )
    @patch("app.main.subprocess.run")
    def test_pass_signature_uses_sha256(self, subprocess_run) -> None:
        def write_signature(command, **kwargs):
            output_path = Path(command[command.index("-out") + 1])
            output_path.write_bytes(b"signature")
            return subprocess.CompletedProcess(command, 0)

        subprocess_run.side_effect = write_signature

        signature = _sign_manifest(b"manifest")

        self.assertEqual(signature, b"signature")
        command = subprocess_run.call_args.args[0]
        md_index = command.index("-md")
        self.assertEqual(command[md_index + 1], "sha256")

    @patch.dict("os.environ", {"PKPASS_SIGNING_MODE": "signed"}, clear=True)
    def test_signed_mode_requires_apple_identifiers(self) -> None:
        with self.assertRaisesRegex(ValueError, "PASS_TYPE_IDENTIFIER"):
            build_pkpass(self.contact)


if __name__ == "__main__":
    unittest.main()
