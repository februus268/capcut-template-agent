import base64
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from src.tools import asset_builder


def _png_data():
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), color=(40, 100, 180)).save(buffer, format="PNG")
    return buffer.getvalue()


def _post_context(payload):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    context = MagicMock()
    context.__enter__.return_value = response
    context.__exit__.return_value = False
    return context


class GenerateCloudflareBackgroundTests(unittest.TestCase):
    def setUp(self):
        # Use dummy credentials only; never inspect the caller's environment.
        self.environment = patch.dict(
            os.environ,
            {
                "CLOUDFLARE_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
                "CLOUDFLARE_API_TOKEN": "test-api-token",
            },
            clear=True,
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.image = _png_data()
        self.payload = {
            "result": {"image": base64.b64encode(self.image).decode("ascii")}
        }
    def generate(self, prompt, reference=None):
        from pathlib import Path
        return asset_builder._generate_cloudflare_background(prompt, Path(reference) if reference else None, account_id=os.environ["CLOUDFLARE_ACCOUNT_ID"], api_token=os.environ["CLOUDFLARE_API_TOKEN"])

    def assert_png_result(self, result):
        self.assertIsInstance(result, Image.Image)
        self.assertEqual(result.size, asset_builder.SLOT_SIZE)

    def test_prompt_auth_and_multipart(self):
        prompt = "A quiet mountain lake"
        with patch.object(
            asset_builder.requests, "post", return_value=_post_context(self.payload)
        ) as post:
            result = self.generate(prompt)

        post.assert_called_once()
        request = post.call_args.kwargs
        self.assertEqual(
            request["headers"]["Authorization"], "Bearer test-api-token"
        )
        self.assertTrue(request.get("files"), "expected multipart form data")
        self.assertIn(prompt, repr(request.get("data", {})) + repr(request["files"]))
        self.assert_png_result(result)

    def test_reference_image_upload_uses_temporary_file(self):
        reference = b"reference image data"
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as reference_file:
            reference_file.write(reference)
            reference_file.flush()
            reference_file.close()
            self.addCleanup(Path(reference_file.name).unlink, missing_ok=True)
            with patch.object(
                asset_builder.requests, "post", return_value=_post_context(self.payload)
            ) as post:
                result = self.generate(
                    "Create a variation", reference_file.name
                )

        entries = post.call_args.kwargs["files"]
        entries = entries.values() if isinstance(entries, dict) else entries
        uploaded = []
        for entry in entries:
            for value in entry if isinstance(entry, tuple) else (entry,):
                if hasattr(value, "read"):
                    position = value.tell()
                    value.seek(0)
                    uploaded.append(value.read())
                    value.seek(position)
                elif isinstance(value, bytes):
                    uploaded.append(value)
        self.assertIn(reference, uploaded)
        self.assert_png_result(result)

    def test_invalid_account_id_does_not_post(self):
        os.environ["CLOUDFLARE_ACCOUNT_ID"] = "invalid"
        with patch.object(asset_builder.requests, "post") as post:
            with self.assertRaises((ValueError, RuntimeError)):
                self.generate("A test prompt")
        post.assert_not_called()

    def test_malformed_responses_are_rejected(self):
        for payload in ({}, {"result": {}}, {"result": {"image": "%%%"}}):
            with self.subTest(payload=payload):
                with patch.object(
                    asset_builder.requests, "post", return_value=_post_context(payload)
                ):
                    with self.assertRaises(Exception):
                        self.generate("A test prompt")


if __name__ == "__main__":
    unittest.main()
