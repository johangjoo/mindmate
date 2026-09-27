from __future__ import annotations

"""JSON 설정을 읽고 프로젝트 내부 경로를 안전하게 해석합니다."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Settings:
    """원본 설정과 프로젝트 기준 경로를 함께 보관하는 읽기 전용 객체."""
    root: Path
    raw: dict[str, Any]

    @property
    def thresholds(self) -> dict[str, float]:
        """사건과 개입 판단에 사용되는 임계값 모음."""
        return self.raw["thresholds"]

    def project_path(self, key: str) -> Path:
        """paths 항목을 절대 경로로 변환하고 프로젝트 밖 접근을 차단합니다."""
        # 설정에 실수로 절대 경로나 ../가 들어가도 프로젝트 밖에 기록하지 않는다.
        candidate = (self.root / self.raw["paths"][key]).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError(f"프로젝트 외부 경로는 사용할 수 없습니다: {candidate}")
        return candidate


def load_settings(root: Path, config_path: Path | None = None) -> Settings:
    """기본 또는 지정된 JSON 설정을 UTF-8로 읽습니다."""
    root = root.resolve()
    path = (config_path or root / "config" / "default.json").resolve()
    if path != root and root not in path.parents:
        raise ValueError("설정 파일은 프로젝트 폴더 내부에 있어야 합니다.")
    with path.open(encoding="utf-8") as file:
        return Settings(root=root, raw=json.load(file))
