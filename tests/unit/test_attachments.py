"""Tests for src/relay/attachments.py"""

import os
import tempfile
import pytest
from src.relay.attachments import get_attachment_paths, format_attachment_info


class TestGetAttachmentPaths:
    """Tests for get_attachment_paths function."""

    @pytest.fixture
    def signal_dir(self, tmp_path):
        """Create a temporary signal config directory with attachments."""
        attachments_dir = tmp_path / "attachments"
        attachments_dir.mkdir()
        return str(tmp_path)

    def _create_attachment(self, signal_dir, attachment_id):
        """Helper to create a fake attachment file."""
        path = os.path.join(signal_dir, "attachments", attachment_id)
        with open(path, "w") as f:
            f.write("fake attachment data")
        return path

    def test_valid_attachment(self, signal_dir):
        """Returns path for valid attachment ID."""
        self._create_attachment(signal_dir, "abc123")
        attachments = [{"id": "abc123", "contentType": "image/jpeg"}]

        result = get_attachment_paths(attachments, signal_dir)

        assert len(result) == 1
        assert result[0].endswith("abc123")

    def test_multiple_attachments(self, signal_dir):
        """Returns paths for multiple valid attachments."""
        self._create_attachment(signal_dir, "att1")
        self._create_attachment(signal_dir, "att2")
        attachments = [
            {"id": "att1", "contentType": "image/jpeg"},
            {"id": "att2", "contentType": "image/png"},
        ]

        result = get_attachment_paths(attachments, signal_dir)

        assert len(result) == 2

    def test_missing_attachment_file(self, signal_dir):
        """Skips attachments whose files don't exist."""
        attachments = [{"id": "nonexistent", "contentType": "image/jpeg"}]

        result = get_attachment_paths(attachments, signal_dir)

        assert result == []

    def test_missing_id_field(self, signal_dir):
        """Skips attachments without id field."""
        attachments = [{"contentType": "image/jpeg"}]

        result = get_attachment_paths(attachments, signal_dir)

        assert result == []

    def test_empty_list(self, signal_dir):
        """Returns empty list for no attachments."""
        result = get_attachment_paths([], signal_dir)

        assert result == []

    def test_path_traversal_dotdot(self, signal_dir):
        """Blocks path traversal with '../' in attachment ID."""
        attachments = [{"id": "../../../etc/passwd"}]

        result = get_attachment_paths(attachments, signal_dir)

        assert result == []

    def test_path_traversal_encoded(self, signal_dir):
        """Blocks path traversal with special characters."""
        attachments = [{"id": "..%2F..%2Fetc%2Fpasswd"}]

        result = get_attachment_paths(attachments, signal_dir)

        assert result == []

    def test_path_traversal_absolute(self, signal_dir):
        """Blocks absolute path in attachment ID."""
        attachments = [{"id": "/etc/passwd"}]

        result = get_attachment_paths(attachments, signal_dir)

        assert result == []

    def test_path_traversal_dotdot_valid_chars(self, signal_dir):
        """Blocks traversal even with otherwise valid characters."""
        # dots are not alphanumeric, so this should be rejected
        attachments = [{"id": ".."}]

        result = get_attachment_paths(attachments, signal_dir)

        assert result == []

    def test_valid_id_with_dashes_and_underscores(self, signal_dir):
        """Allows attachment IDs with dashes and underscores."""
        self._create_attachment(signal_dir, "abc-123_def")
        attachments = [{"id": "abc-123_def"}]

        result = get_attachment_paths(attachments, signal_dir)

        assert len(result) == 1

    def test_numeric_id(self, signal_dir):
        """Handles numeric attachment IDs."""
        self._create_attachment(signal_dir, "12345")
        attachments = [{"id": 12345}]  # ID as integer

        result = get_attachment_paths(attachments, signal_dir)

        assert len(result) == 1


class TestFormatAttachmentInfo:
    """Tests for format_attachment_info function."""

    def test_empty_list(self):
        """Returns None for empty attachments."""
        assert format_attachment_info([]) is None

    def test_single_with_filename(self):
        """Formats attachment with filename."""
        attachments = [{"contentType": "image/jpeg", "filename": "photo.jpg", "size": 204800}]

        result = format_attachment_info(attachments)

        assert "photo.jpg" in result
        assert "image/jpeg" in result
        assert "200.0KB" in result

    def test_single_without_filename(self):
        """Formats attachment without filename."""
        attachments = [{"contentType": "audio/mpeg", "size": 5242880}]

        result = format_attachment_info(attachments)

        assert "audio/mpeg" in result
        assert "5.0MB" in result

    def test_multiple_attachments(self):
        """Formats multiple attachments space-separated."""
        attachments = [
            {"contentType": "image/jpeg", "filename": "a.jpg", "size": 1024},
            {"contentType": "image/png", "filename": "b.png", "size": 2048},
        ]

        result = format_attachment_info(attachments)

        assert "a.jpg" in result
        assert "b.png" in result

    def test_small_file_bytes(self):
        """Shows bytes for small files."""
        attachments = [{"contentType": "text/plain", "size": 42}]

        result = format_attachment_info(attachments)

        assert "42B" in result
