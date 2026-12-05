# src/core/thumbnail.py
import cv2
import hashlib
import logging
import os
from pathlib import Path
from typing import Optional

from .paths import THUMBNAIL_DIR

logger = logging.getLogger(__name__)


class ThumbnailGenerator:
    """Generate thumbnails for video files"""

    def __init__(self, thumbnail_dir: str = THUMBNAIL_DIR, size: tuple = (160, 120)):
        # Absolute on purpose: a relative default followed the working
        # directory, which scattered thumbnails and broke cached paths.
        self.thumbnail_dir = os.path.abspath(thumbnail_dir)
        self.size = size

        # Create thumbnail directory if it doesn't exist
        Path(self.thumbnail_dir).mkdir(parents=True, exist_ok=True)

    def generate_thumbnail(self, video_path: str) -> Optional[str]:
        """
        Generate thumbnail for a video file
        Args:
            video_path: Path to video file
        Returns:
            Path to generated thumbnail or None if failed
        """
        try:
            # Create unique thumbnail filename based on video path
            video_hash = hashlib.md5(video_path.encode()).hexdigest()
            thumbnail_filename = f"{video_hash}.jpg"
            thumbnail_path = os.path.join(self.thumbnail_dir, thumbnail_filename)

            # Skip if thumbnail already exists
            if os.path.exists(thumbnail_path):
                return thumbnail_path

            # Open video file
            cap = cv2.VideoCapture(video_path)
            if not cap.isOpened():
                return None

            # Get frame from 10% into the video (avoid black intro frames)
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if frame_count > 0:
                target_frame = max(1, int(frame_count * 0.1))
                cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)

            # Read frame
            ret, frame = cap.read()
            cap.release()

            if not ret or frame is None:
                return None

            # Resize frame to thumbnail size
            thumbnail = cv2.resize(frame, self.size)

            # Save thumbnail
            success = cv2.imwrite(thumbnail_path, thumbnail)

            if success:
                return thumbnail_path
            else:
                return None

        except Exception as e:
            # A thumbnail is cosmetic: log it, never print to a console the
            # packaged build does not have.
            logger.warning("Thumbnail failed for %s: %s", video_path, e)
            return None
