from __future__ import annotations

import json
import mimetypes
import re
import uuid
import zipfile
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from .backup import create_backup, list_backups, prune_backups, restore_backup, validate_backup
from .config import (
    APP_ROOT,
    BACKUPS_DIR,
    DB_PATH,
    DATA_DIR,
    EXPORTS_DIR,
    STANDARD_STAGING_DIR,
    WEB_DIR,
    ensure_directories,
)
from .db import Database
from .exports import export_paper_docx, export_paper_pdf
from .standard_package import commit_standard_package, validate_standard_package

APP_VERSION = "1.1.0"


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


class AppServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], database: Database):
        super().__init__(address, RequestHandler)
        self.database = database


class RequestHandler(BaseHTTPRequestHandler):
    server: AppServer

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[题库] {self.address_string()} - {fmt % args}")

    def _send_json(self, value: object, status: int = 200) -> None:
        body = _json_bytes(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, cache: bool = False) -> None:
        if not path.is_file():
            self._not_found()
            return
        content_type, _ = mimetypes.guess_type(path.name)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Cache-Control", "public, max-age=3600" if cache else "no-store")
        self.end_headers()
        # 分块读取，避免把整份 PDF 一次性读进内存
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(256 * 1024), b""):
                self.wfile.write(block)

    def _not_found(self, message: str = "接口或资源不存在。") -> None:
        self._send_json({"error": message}, status=404)

    def _send_download(self, path: Path) -> None:
        if not path.is_file():
            raise FileNotFoundError("文件不存在。")
        body = path.read_bytes()
        content_type, _ = mimetypes.guess_type(path.name)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        value = json.loads(raw.decode("utf-8")) if raw else {}
        if not isinstance(value, dict):
            raise ValueError("请求格式错误。")
        return value

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/standard-imports":
                self._send_json(self.server.database.list_standard_batches())
                return
            if parsed.path == "/api/dashboard":
                self._send_json(self.server.database.dashboard_stats())
                return
            if parsed.path == "/api/filter-options":
                self._send_json(self.server.database.list_filter_options())
                return
            if parsed.path == "/api/knowledge-catalog":
                self._send_json(self.server.database.knowledge_catalog())
                return
            if parsed.path == "/api/knowledge-points":
                self._send_json(self.server.database.knowledge_manage_data())
                return
            if parsed.path == "/api/knowledge-points/export":
                body, filename = self.server.database.export_knowledge_text()
                data = body.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header(
                    "Content-Disposition",
                    f"attachment; filename=\"knowledge_points.json\"; filename*=UTF-8''{quote(filename)}",
                )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if parsed.path == "/api/review-progress":
                self._send_json(self.server.database.review_progress())
                return
            if parsed.path == "/api/backups":
                self._send_json(list_backups())
                return
            if parsed.path == "/api/system-info":
                self._send_json(self._system_info())
                return
            if parsed.path == "/api/bank/questions":
                query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
                self._send_json(self.server.database.search_bank_questions(query))
                return
            bank_question = re.fullmatch(r"/api/bank/questions/(\d+)", parsed.path)
            if bank_question:
                item = self.server.database.get_bank_question(int(bank_question.group(1)))
                if not item:
                    raise FileNotFoundError("题目不存在。")
                self._send_json(item)
                return
            bank_image = re.fullmatch(r"/api/bank/images/(\d+)", parsed.path)
            if bank_image:
                with self.server.database.connect() as conn:
                    row = conn.execute("SELECT stored_path FROM standard_question_images WHERE id=?", (int(bank_image.group(1)),)).fetchone()
                if not row:
                    raise FileNotFoundError("图片不存在。")
                self._send_file(Path(row[0]), cache=True)
                return
            source_pdf = re.fullmatch(r"/api/bank/questions/(\d+)/source-pdf", parsed.path)
            if source_pdf:
                item = self.server.database.get_bank_question(int(source_pdf.group(1)))
                if not item or not item.get("source_pdf_path"):
                    raise FileNotFoundError("这道题没有关联原始 PDF。")
                self._send_file(Path(item["source_pdf_path"]), cache=True)
                return
            if parsed.path == "/api/papers":
                self._send_json(self.server.database.list_papers())
                return
            paper_match = re.fullmatch(r"/api/papers/(\d+)", parsed.path)
            if paper_match:
                paper = self.server.database.get_paper(int(paper_match.group(1)))
                if not paper:
                    raise FileNotFoundError("组卷清单不存在。")
                self._send_json(paper)
                return
            export_match = re.fullmatch(r"/api/exports/([^/]+)", parsed.path)
            if export_match:
                self._send_download(EXPORTS_DIR / Path(unquote(export_match.group(1))).name)
                return
            backup_match = re.fullmatch(r"/api/backups/([^/]+)", parsed.path)
            if backup_match:
                self._send_download(BACKUPS_DIR / Path(unquote(backup_match.group(1))).name)
                return
            if parsed.path in ("/", "/index.html"):
                self._send_file(WEB_DIR / "index.html")
                return
            static_match = re.fullmatch(
                r"/((?:app\.js|styles\.css)|vendor/[\w./-]+\.(?:js|css|woff2?|ttf))",
                parsed.path,
            )
            if static_match:
                target = (WEB_DIR / static_match.group(1)).resolve()
                web_root = WEB_DIR.resolve()
                if target != web_root and web_root not in target.parents:
                    raise FileNotFoundError("非法路径。")
                self._send_file(target)
                return
            self._not_found()
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)

    def _system_info(self) -> dict:
        def folder_size(root: Path) -> int:
            if not root.is_dir():
                return 0
            return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())

        return {
            "version": APP_VERSION,
            "app_root": str(APP_ROOT),
            "data_dir": str(DATA_DIR),
            "db_size": DB_PATH.stat().st_size if DB_PATH.is_file() else 0,
            "data_size": folder_size(DATA_DIR),
            "backups": list_backups(),
            "python_started": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/standard-packages/preflight":
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    raise ValueError("没有收到 ZIP 文件。")
                if length > 512 * 1024 * 1024:
                    raise ValueError("单个标准包不能超过 512 MB。")
                original_filename = Path(
                    unquote(self.headers.get("X-Filename", "standard-package.zip"))
                ).name
                if not original_filename.lower().endswith(".zip"):
                    raise ValueError("请选择 ZIP 标准题库包。")
                token = uuid.uuid4().hex
                zip_path = STANDARD_STAGING_DIR / f"{token}.zip"
                remaining = length
                with zip_path.open("wb") as stream:
                    while remaining:
                        block = self.rfile.read(min(1024 * 1024, remaining))
                        if not block:
                            raise ValueError("ZIP 文件上传不完整。")
                        stream.write(block)
                        remaining -= len(block)
                report = validate_standard_package(zip_path)
                duplicates = self.server.database.duplicate_question_keys(report.get("manifest", {})) if report.get("valid") else []
                if duplicates:
                    report["errors"].append("题库中已存在相同题源和原题号：" + "；".join(duplicates[:20]))
                    report["valid"] = False
                public_report = {key: value for key, value in report.items() if key != "manifest"}
                public_report["original_filename"] = original_filename
                if report["valid"]:
                    public_report["token"] = token
                else:
                    zip_path.unlink(missing_ok=True)
                    public_report["token"] = None
                self._send_json(public_report)
                return
            if parsed.path == "/api/loose-packages/preflight":
                report, token, original_filename = self._preflight_loose_package()
                public_report = {key: value for key, value in report.items() if key != "manifest"}
                public_report["original_filename"] = original_filename
                public_report["token"] = token if report["valid"] else None
                if not report["valid"]:
                    (STANDARD_STAGING_DIR / f"{token}.zip").unlink(missing_ok=True)
                self._send_json(public_report)
                return
            commit_match = re.fullmatch(
                r"/api/standard-packages/([a-f0-9]{32})/commit", parsed.path
            )
            if commit_match:
                token = commit_match.group(1)
                zip_path = STANDARD_STAGING_DIR / f"{token}.zip"
                if not zip_path.is_file():
                    raise FileNotFoundError("预检文件已失效，请重新选择 ZIP。")
                original_filename = Path(
                    unquote(self.headers.get("X-Filename", "standard-package.zip"))
                ).name
                report = validate_standard_package(zip_path)
                if not report["valid"]:
                    raise ValueError("再次校验未通过，请重新生成标准包。")
                result = commit_standard_package(
                    self.server.database, zip_path, original_filename, report
                )
                zip_path.unlink(missing_ok=True)
                self._send_json(result, status=201)
                return
            bank_question = re.fullmatch(r"/api/bank/questions/(\d+)", parsed.path)
            if bank_question:
                self.server.database.update_bank_question(int(bank_question.group(1)), self._read_json())
                self._send_json({"ok": True})
                return
            if parsed.path == "/api/bank/questions/bulk":
                payload = self._read_json()
                count = self.server.database.bulk_update_questions(
                    [int(value) for value in payload.get("ids", [])],
                    review_status=payload.get("review_status"),
                    difficulty=payload.get("difficulty"),
                    question_type=payload.get("question_type"),
                    knowledge_points=payload.get("knowledge_points"),
                    knowledge_mode=payload.get("knowledge_mode", "append"),
                )
                self._send_json({"ok": True, "count": count})
                return
            if parsed.path == "/api/knowledge-points":
                payload = self._read_json()
                self._send_json(self.server.database.add_knowledge_point(payload), status=201)
                return
            if parsed.path == "/api/knowledge-points/rename":
                payload = self._read_json()
                self._send_json(
                    self.server.database.rename_knowledge_point(
                        int(payload.get("level", 0)),
                        payload.get("target", {}),
                        payload.get("new_name", ""),
                    )
                )
                return
            if parsed.path == "/api/knowledge-points/delete":
                payload = self._read_json()
                self._send_json(
                    self.server.database.delete_knowledge_point(
                        int(payload.get("level", 0)), payload.get("target", {})
                    )
                )
                return
            if parsed.path == "/api/knowledge-points/reorder":
                payload = self._read_json()
                self._send_json(
                    self.server.database.reorder_knowledge_points(
                        int(payload.get("level", 0)),
                        payload.get("parent", {}),
                        payload.get("order", []),
                    )
                )
                return
            if parsed.path == "/api/knowledge-points/import":
                payload = self._read_json()
                self._send_json(
                    self.server.database.import_knowledge_points(
                        payload.get("catalog", {}), payload.get("mode", "merge")
                    )
                )
                return
            if parsed.path == "/api/papers":
                payload = self._read_json()
                paper_id = self.server.database.create_paper(str(payload.get("title", "")))
                self._send_json({"id": paper_id}, status=201)
                return
            paper_match = re.fullmatch(r"/api/papers/(\d+)", parsed.path)
            if paper_match:
                self.server.database.update_paper(int(paper_match.group(1)), self._read_json())
                self._send_json({"ok": True})
                return
            duplicate_match = re.fullmatch(r"/api/papers/(\d+)/duplicate", parsed.path)
            if duplicate_match:
                new_id = self.server.database.duplicate_paper(int(duplicate_match.group(1)))
                if not new_id:
                    raise FileNotFoundError("组卷清单不存在。")
                self._send_json({"id": new_id}, status=201)
                return
            export_match = re.fullmatch(r"/api/papers/(\d+)/export/(docx|pdf)", parsed.path)
            if export_match:
                paper_id = int(export_match.group(1))
                if export_match.group(2) == "docx":
                    path, warnings = export_paper_docx(self.server.database, paper_id)
                else:
                    path, warnings = export_paper_pdf(self.server.database, paper_id)
                self._send_json({"filename": path.name, "download_url": f"/api/exports/{quote(path.name)}", "warnings": warnings})
                return
            if parsed.path == "/api/backups/create":
                path = create_backup()
                self._send_json({"filename": path.name, "download_url": f"/api/backups/{quote(path.name)}"}, status=201)
                return
            if parsed.path == "/api/backups/cleanup":
                self._send_json(prune_backups(int(self._read_json().get("keep", 5))))
                return
            if parsed.path == "/api/backups/restore":
                if self.headers.get("X-Confirm-Restore") != "RESTORE":
                    raise ValueError("恢复前必须二次确认。")
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 4 * 1024 * 1024 * 1024:
                    raise ValueError("备份文件大小无效。")
                token = uuid.uuid4().hex
                path = STANDARD_STAGING_DIR / f"restore-{token}.zip"
                with path.open("wb") as stream:
                    remaining = length
                    while remaining:
                        block = self.rfile.read(min(1024 * 1024, remaining))
                        if not block:
                            break
                        stream.write(block)
                        remaining -= len(block)
                report = validate_backup(path)
                if not report["valid"]:
                    path.unlink(missing_ok=True)
                    raise ValueError("；".join(report["errors"]))
                safety = restore_backup(path)
                path.unlink(missing_ok=True)
                self.server.database.initialize()
                self._send_json({"ok": True, "safety_backup": safety.name})
                return
            self._not_found()
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        try:
            batch_match = re.fullmatch(r"/api/standard-imports/(\d+)", parsed.path)
            if batch_match:
                if self.headers.get("X-Confirm-Delete") != "DELETE":
                    raise ValueError("删除批次前必须二次确认。")
                self._send_json(self.server.database.delete_standard_batch(int(batch_match.group(1))))
                return
            paper_match = re.fullmatch(r"/api/papers/(\d+)", parsed.path)
            if paper_match:
                self.server.database.delete_paper(int(paper_match.group(1)))
                self._send_json({"ok": True})
                return
            match = re.fullmatch(r"/api/bank/questions/(\d+)", parsed.path)
            if not match:
                self._not_found()
                return
            if self.headers.get("X-Confirm-Delete") != "DELETE":
                raise ValueError("删除前必须二次确认。")
            self.server.database.soft_delete_bank_question(int(match.group(1)))
            self._send_json({"ok": True})
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)

    def _read_multipart(self, limit: int = 512 * 1024 * 1024) -> list[tuple[str, str | None, bytes]]:
        """自解析 multipart/form-data，替代 Python 3.13 已移除的 cgi.FieldStorage。"""
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("请上传 JSON 及对应资源文件。")
        boundary_match = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', content_type)
        if not boundary_match:
            raise ValueError("上传数据格式错误，缺少分隔符。")
        boundary = (boundary_match.group(1) or boundary_match.group(2)).strip()
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise ValueError("没有收到上传内容。")
        if length > limit:
            raise ValueError("上传内容超过 512 MB。")
        raw = self.rfile.read(length)
        delimiter = b"--" + boundary.encode("utf-8")
        parts: list[tuple[str, str | None, bytes]] = []
        for chunk in raw.split(delimiter):
            if chunk.startswith(b"\r\n"):
                chunk = chunk[2:]
            if chunk.endswith(b"\r\n"):
                chunk = chunk[:-2]
            if not chunk or chunk.startswith(b"--"):
                continue
            head, separator, body = chunk.partition(b"\r\n\r\n")
            if not separator:
                continue
            headers = head.decode("utf-8", "replace")
            name_match = re.search(r'name="([^"]*)"', headers)
            filename_match = re.search(r'filename="([^"]*)"', headers)
            parts.append(
                (
                    name_match.group(1) if name_match else "",
                    filename_match.group(1) if filename_match else None,
                    body,
                )
            )
        return parts

    def _preflight_loose_package(self) -> tuple[dict, str, str]:
        parts = self._read_multipart()
        manifest_parts = [item for item in parts if item[0] == "manifest"]
        if not manifest_parts:
            raise ValueError("缺少 JSON 文件。")
        _, manifest_name, raw = manifest_parts[0]
        try:
            manifest = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"JSON 文件格式错误：{exc}") from exc
        by_name = {
            Path(name).name: body
            for field, name, body in parts
            if field == "assets" and name
        }
        token = uuid.uuid4().hex
        zip_path = STANDARD_STAGING_DIR / f"{token}.zip"
        expected: set[str] = set()
        for source in manifest.get("sources", []) if isinstance(manifest, dict) else []:
            if isinstance(source, dict) and source.get("original_file"):
                expected.add(source["original_file"])
        for question in manifest.get("questions", []) if isinstance(manifest, dict) else []:
            if isinstance(question, dict):
                expected.update(question.get("images", []) if isinstance(question.get("images", []), list) else [])
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            for relative in expected:
                item = by_name.get(Path(relative).name)
                if item is not None:
                    archive.writestr(relative, item)
        report = validate_standard_package(zip_path)
        duplicates = self.server.database.duplicate_question_keys(report.get("manifest", {})) if report.get("valid") else []
        if duplicates:
            report["errors"].append("题库中已存在相同题源和原题号：" + "；".join(duplicates[:20]))
            report["valid"] = False
        filename = Path(manifest_name or "questions.json").name
        return report, token, filename


def create_server(host: str = "127.0.0.1", port: int = 8765) -> AppServer:
    ensure_directories()
    database = Database(DB_PATH)
    database.initialize()
    return AppServer((host, port), database)
