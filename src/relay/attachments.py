"""Attachment handling for Informinator relay."""

import logging
import os
from typing import List, Optional

logger = logging.getLogger(__name__)


def get_attachment_paths(attachments: List[dict], signal_config_dir: str = "/signal-cli-config") -> List[str]:
    """Resolve attachment file paths from Signal attachment metadata.

    Signal-CLI stores downloaded attachments in its config directory.
    The attachment ID can be used to find the file.

    Args:
        attachments: List of attachment dicts from Signal envelope
        signal_config_dir: Path to signal-cli config directory

    Returns:
        List of absolute file paths to attachment files
    """
    paths = []
    attachments_dir = os.path.realpath(os.path.join(signal_config_dir, "attachments"))

    for attachment in attachments:
        attachment_id = attachment.get("id")
        if not attachment_id:
            continue

        # Validate attachment ID to prevent path traversal
        # Signal-cli IDs are base64-url encoded and may include a file extension
        attachment_id_str = str(attachment_id)
        if not attachment_id_str.replace("-", "").replace("_", "").replace(".", "").isalnum():
            logger.warning(f"Invalid attachment ID rejected: {attachment_id_str[:30]}")
            continue

        # Signal-CLI stores attachments with their ID as filename
        path = os.path.realpath(os.path.join(attachments_dir, attachment_id_str))
        if not path.startswith(attachments_dir + os.sep):
            logger.warning(f"Path traversal attempt blocked for attachment: {attachment_id_str[:20]}")
            continue
        if os.path.exists(path):
            # If original filename is available, create a hard link with that name
            # so signal-cli sends it with the correct filename
            original_filename = attachment.get("filename")
            if original_filename:
                link_path = _create_filename_link(path, original_filename, attachments_dir)
                paths.append(link_path if link_path else path)
            else:
                paths.append(path)
        else:
            logger.warning(f"Attachment file not found: {path}")

    return paths


def _create_filename_link(actual_path: str, original_filename: str, attachments_dir: str) -> Optional[str]:
    """Create a hard link with the original filename in the attachments directory.

    This allows signal-cli to send the attachment with its original filename
    instead of the internal ID-based name. Uses a hard link in the shared
    attachments directory so the signal-cli daemon container can access it.
    """
    try:
        # Sanitize filename (keep only the basename to prevent path traversal)
        safe_filename = os.path.basename(original_filename)
        if not safe_filename:
            return None

        # Create in a subdirectory to avoid polluting the main attachments dir
        renamed_dir = os.path.join(attachments_dir, "_renamed")
        os.makedirs(renamed_dir, exist_ok=True)

        link_path = os.path.join(renamed_dir, safe_filename)

        # Remove existing link if present (e.g., same filename sent again)
        if os.path.exists(link_path):
            os.unlink(link_path)

        os.link(actual_path, link_path)
        return link_path
    except Exception as e:
        logger.warning(f"Failed to create filename link: {e}")
        return None


def format_attachment_info(attachments: List[dict]) -> Optional[str]:
    """Format attachment metadata for display in forwarded messages.

    Args:
        attachments: List of attachment dicts from Signal envelope

    Returns:
        Formatted string describing attachments, or None if empty
    """
    if not attachments:
        return None

    parts = []
    for att in attachments:
        content_type = att.get("contentType", "unknown")
        filename = att.get("filename")
        size = att.get("size", 0)

        if filename:
            parts.append(f"[{filename} ({content_type}, {_format_size(size)})]")
        else:
            parts.append(f"[{content_type}, {_format_size(size)}]")

    return " ".join(parts)


def _format_size(size_bytes: int) -> str:
    """Format byte count as human-readable string."""
    if size_bytes < 1024:
        return f"{size_bytes}B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f}KB"
    else:
        return f"{size_bytes / (1024 * 1024):.1f}MB"
