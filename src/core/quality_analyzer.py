# src/core/quality_analyzer.py
"""Rank duplicate files by quality so the best copy is kept."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional

import cv2

# Weights must sum to 1.0; duration is a completeness signal, not quality.
QUALITY_WEIGHTS = {
    "resolution": 0.45,
    "bitrate": 0.35,
    "size": 0.20,
}

_RESOLUTION_TIERS = (
    (3840 * 2160, 1.20),
    (2560 * 1440, 1.10),
    (1920 * 1080, 1.00),
    (1280 * 720, 0.80),
    (854 * 480, 0.60),
    (640 * 360, 0.40),
    (320 * 240, 0.25),
)


def format_duration(seconds: float) -> str:
    if seconds <= 0:
        return "0s"
    if seconds < 60:
        return f"{seconds:.0f}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m {int(seconds % 60)}s"
    return f"{int(seconds // 3600)}h {int((seconds % 3600) // 60)}m"


def enrich_metadata(metadata: Dict, size_bytes: Optional[int] = None) -> Dict:
    """Derive the fields the quality score and the UI need.

    The hasher only reports container facts (width, height, fps, duration);
    bitrate and pixel count are computed here so both the scanner cache and
    the on-demand reader agree.
    """
    data = dict(metadata)
    # "size" comes from the cache column, "file_size" from a fresh stat().
    size = int(
        size_bytes
        if size_bytes is not None
        else (data.get("file_size") or data.get("size") or 0)
    )
    if size:
        data["file_size"] = size
        data["size"] = size
        data["file_size_mb"] = round(size / (1024 * 1024), 2)

    width = int(data.get("width") or 0)
    height = int(data.get("height") or 0)
    if width and height:
        data["pixel_count"] = width * height
        data["aspect_ratio"] = round(width / height, 2)
        data["resolution"] = f"{width}x{height}"

    duration = float(data.get("duration") or 0)
    if duration > 0 and size:
        bitrate = size * 8 / duration
        data["bitrate"] = bitrate
        data["bitrate_kbps"] = round(bitrate / 1000, 2)
    data["duration_formatted"] = format_duration(duration)
    return data


class VideoQualityAnalyzer:
    """Compute a 0-1.2 quality score and pick the copy to keep."""

    def get_video_metadata(self, file_path: str) -> Dict:
        try:
            if not os.path.exists(file_path):
                return {}
            stat = os.stat(file_path)
            metadata: Dict = {
                "file_size": stat.st_size,
                "file_size_mb": round(stat.st_size / (1024 * 1024), 2),
                "modified": stat.st_mtime,
                "filename": Path(file_path).name,
            }

            cap = cv2.VideoCapture(file_path)
            if not cap.isOpened():
                cap.release()
                return metadata
            try:
                width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            finally:
                cap.release()

            duration = frame_count / fps if fps > 0 else 0
            metadata.update(
                {
                    "width": width,
                    "height": height,
                    "fps": round(fps, 3),
                    "frame_count": frame_count,
                    "duration": round(duration, 2),
                    "duration_ms": int(round(duration * 1000)),
                }
            )
            return enrich_metadata(metadata, stat.st_size)
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def calculate_quality_score(self, metadata: Dict) -> float:
        if not metadata or "error" in metadata:
            return 0.0

        pixel_count = int(metadata.get("pixel_count") or 0)
        resolution_score = 0.0
        for pixels, score in _RESOLUTION_TIERS:
            if pixel_count >= pixels:
                resolution_score = score
                break

        bitrate_score = min(float(metadata.get("bitrate_kbps") or 0) / 8000, 1.0)

        duration = float(metadata.get("duration") or 0)
        size_mb = float(metadata.get("file_size_mb") or 0)
        per_minute = size_mb / (duration / 60) if duration > 0 else 0
        size_score = min(per_minute / 80, 1.0)

        score = (
            resolution_score * QUALITY_WEIGHTS["resolution"]
            + bitrate_score * QUALITY_WEIGHTS["bitrate"]
            + size_score * QUALITY_WEIGHTS["size"]
        )
        return round(score, 3)

    # Backwards-compatible private alias.
    _calculate_quality_score = calculate_quality_score

    def analyze_duplicate_group(
        self, file_paths: List[str], metadata_map: Optional[Dict[str, Dict]] = None
    ) -> Dict:
        """Rank a group; ``metadata_map`` avoids re-opening every video."""
        if len(file_paths) < 2:
            return {"files": [], "recommendation": None, "duration_differences": 0.0}

        metadata_map = metadata_map or {}
        file_data = []
        for file_path in file_paths:
            metadata = metadata_map.get(file_path) or self.get_video_metadata(file_path)
            # Callers may pass raw cache rows, which lack the derived fields.
            # Normalising here keeps the ranking independent of cache age.
            metadata = enrich_metadata(metadata)
            file_data.append(
                {
                    "path": file_path,
                    "filename": Path(file_path).name,
                    "metadata": metadata,
                    "quality_score": self.calculate_quality_score(metadata),
                }
            )

        # The score saturates at 1.0 for many HD files; break ties on finer
        # signals so "keep the best copy" never falls back to list order.
        file_data.sort(
            key=lambda item: (
                item["quality_score"],
                int(item["metadata"].get("pixel_count") or 0),
                float(item["metadata"].get("bitrate_kbps") or 0),
                float(item["metadata"].get("file_size_mb") or 0),
            ),
            reverse=True,
        )
        best = file_data[0]
        to_delete = file_data[1:]

        return {
            "files": file_data,
            "recommendation": {
                "keep": best["path"],
                "delete": [item["path"] for item in to_delete],
                "best_file": best,
                "space_saved_mb": round(
                    sum(item["metadata"].get("file_size_mb", 0) for item in to_delete), 2
                ),
                "quality_differences": self._get_group_quality_differences(file_data),
            },
            "duration_differences": self._get_group_duration_differences(file_data),
        }

    def _get_group_duration_differences(self, file_data: List[Dict]) -> float:
        if len(file_data) < 2:
            return 0.0
        durations = [item["metadata"].get("duration", 0) or 0 for item in file_data]
        return round(max(durations) - min(durations), 2)

    def _get_group_quality_differences(self, file_data: List[Dict]) -> List[str]:
        if len(file_data) < 2:
            return []
        best = file_data[0]
        return [
            f"{item['filename']}: "
            + "; ".join(self._get_quality_reasons(best["metadata"], item["metadata"]))
            for item in file_data[1:]
        ]

    @staticmethod
    def _get_quality_reasons(metadata1: Dict, metadata2: Dict) -> List[str]:
        reasons = []

        pixels1 = metadata1.get("pixel_count", 0) or 0
        pixels2 = metadata2.get("pixel_count", 0) or 0
        if pixels1 != pixels2:
            higher = metadata1 if pixels1 > pixels2 else metadata2
            lower = metadata2 if pixels1 > pixels2 else metadata1
            reasons.append(
                f"resolution {higher.get('resolution', '?')} vs "
                f"{lower.get('resolution', '?')}"
            )

        bitrate1 = metadata1.get("bitrate_kbps", 0) or 0
        bitrate2 = metadata2.get("bitrate_kbps", 0) or 0
        if abs(bitrate1 - bitrate2) > 500:
            reasons.append(f"bitrate {bitrate1:.0f} vs {bitrate2:.0f} kbps")

        size1 = metadata1.get("file_size_mb", 0) or 0
        size2 = metadata2.get("file_size_mb", 0) or 0
        if abs(size1 - size2) > 50:
            reasons.append(f"size {size1:.1f} vs {size2:.1f} MB")

        return reasons or ["very similar quality metrics"]

    @staticmethod
    def _format_duration(seconds: float) -> str:
        return format_duration(seconds)
