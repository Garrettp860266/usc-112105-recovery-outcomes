"""资料读取与基础校验：沿用 manifest 登记的列，按 as-of 过滤可见性。"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path


def parse_day(value):
    if value is None:
        return None
    return date.fromisoformat(value)


def read_jsonl(path):
    records = []
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            record["_line"] = number
            records.append(record)
    return records


def read_tables(directory: Path):
    """读取 manifest 登记的全部资料表，并校验每行字段集合。"""
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    tables = {}
    for name, columns in manifest.items():
        records = read_jsonl(directory / f"{name}.jsonl")
        expected = set(columns)
        for record in records:
            actual = {k for k in record if k != "_line"}
            if actual != expected:
                raise ValueError(f"{name} 第 {record['_line']} 行的字段与登记格式不符")
        tables[name] = records
    return tables, manifest


def file_fingerprint(directory: Path, manifest: dict) -> dict:
    """对输入资料做内容指纹，保证例会快照可复算、可比对。"""
    fingerprint = {}
    for name in sorted(manifest):
        path = directory / f"{name}.jsonl"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        fingerprint[name] = digest
    return fingerprint


def visible_on(received_on: str | None, as_of: date) -> bool:
    """记录是否在例会 as-of 当日已对质控可见（received_on <= as_of）。"""
    if received_on is None:
        return False
    return parse_day(received_on) <= as_of
