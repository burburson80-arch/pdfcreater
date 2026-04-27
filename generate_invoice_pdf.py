from __future__ import annotations

import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from string import Template
from typing import Any

from weasyprint import CSS, HTML


BASE_DIR = Path(__file__).resolve().parent

# If absolute POSIX-style folders exist (e.g. in containers), use them.
# Otherwise, default to local project folders for Windows/macOS convenience.
DATA_DIR = Path("/data") if Path("/data").exists() else BASE_DIR / "data"
TEMPLATES_DIR = Path("/templates") if Path("/templates").exists() else BASE_DIR / "templates"
OUTPUT_DIR = Path("/output") if Path("/output").exists() else BASE_DIR / "output"


def print_menu(title: str, items: list[str]) -> None:
    print(f"\n{title}")
    print("-" * len(title))
    for index, item in enumerate(items, start=1):
        print(f"{index}. {item}")


def select_index(items: list[str], prompt: str) -> int:
    while True:
        raw = input(prompt).strip()
        if not raw.isdigit():
            print("Введите номер варианта (число).")
            continue

        idx = int(raw) - 1
        if 0 <= idx < len(items):
            return idx
        print(f"Введите число от 1 до {len(items)}.")


def discover_files() -> tuple[list[Path], list[Path]]:
    data_files = sorted(
        [
            p
            for p in DATA_DIR.glob("*")
            if p.is_file() and p.suffix.lower() in {".csv", ".json"}
        ],
        key=lambda p: p.name.lower(),
    )
    template_files = sorted(
        [p for p in TEMPLATES_DIR.glob("*") if p.is_file() and p.suffix.lower() in {".html", ".htm"}],
        key=lambda p: p.name.lower(),
    )
    return data_files, template_files


def load_csv_records(path: Path) -> list[dict[str, Any]]:
    try:
        import pandas as pd  # type: ignore

        dataframe = pd.read_csv(path)
        return dataframe.fillna("").to_dict(orient="records")
    except ImportError:
        with path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            reader = csv.DictReader(csv_file)
            return [dict(row) for row in reader]


def normalize_json_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]

    if isinstance(payload, dict):
        if "invoices" in payload and isinstance(payload["invoices"], list):
            return [item for item in payload["invoices"] if isinstance(item, dict)]

        # {"INV-001": {...}, "INV-002": {...}}
        if payload and all(isinstance(v, dict) for v in payload.values()):
            normalized: list[dict[str, Any]] = []
            for key, value in payload.items():
                row = dict(value)
                row.setdefault("invoice_id", str(key))
                normalized.append(row)
            return normalized

        return [payload]

    return []


def load_data_records(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".csv":
        return load_csv_records(path)

    with path.open("r", encoding="utf-8-sig") as json_file:
        payload = json.load(json_file)
    return normalize_json_records(payload)


def find_invoice_key(records: list[dict[str, Any]]) -> str | None:
    if not records:
        return None

    candidate_keys: dict[str, int] = {}
    for row in records:
        for key in row.keys():
            key_norm = re.sub(r"[\s_-]+", "", key).lower()
            score = 0
            if key_norm in {"invoiceid", "invoice"}:
                score = 100
            elif "invoice" in key_norm and "id" in key_norm:
                score = 90
            elif key_norm == "id":
                score = 70

            if score > 0:
                candidate_keys[key] = max(candidate_keys.get(key, 0), score)

    if not candidate_keys:
        return None

    return max(candidate_keys, key=candidate_keys.get)


def build_invoice_index(records: list[dict[str, Any]], invoice_key: str) -> dict[str, dict[str, Any]]:
    invoice_map: dict[str, dict[str, Any]] = {}
    for row in records:
        raw_id = row.get(invoice_key)
        invoice_id = str(raw_id).strip() if raw_id is not None else ""
        if invoice_id:
            invoice_map[invoice_id] = row
    return invoice_map


def flatten_for_template(data: dict[str, Any]) -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(value, (dict, list)):
            flat[key] = json.dumps(value, ensure_ascii=False, indent=2)
        elif value is None:
            flat[key] = ""
        else:
            flat[key] = str(value)
    return flat


def render_template(template_text: str, context: dict[str, str]) -> str:
    rendered = template_text

    # Supports placeholders like {{ invoice_id }} and {{invoice_id}}
    for key, value in context.items():
        pattern = re.compile(r"\{\{\s*" + re.escape(key) + r"\s*\}\}")
        rendered = pattern.sub(value, rendered)

    # Optional fallback for $invoice_id placeholders via string.Template.
    rendered = Template(rendered).safe_substitute(context)
    return rendered


def build_font_css() -> str:
    return """
@font-face {
  font-family: "DejaVu Sans";
  src: local("DejaVu Sans"), local("DejaVuSans");
}
@font-face {
  font-family: "Roboto";
  src: local("Roboto"), local("Roboto Regular");
}
body {
  font-family: "DejaVu Sans", "Roboto", sans-serif;
}
"""


def open_file_in_system_app(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
        return

    if sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
        return

    subprocess.run(["xdg-open", str(path)], check=False)


def main() -> None:
    print("=== Генератор PDF по инвойсам ===")
    print(f"Папка с данными: {DATA_DIR}")
    print(f"Папка с шаблонами: {TEMPLATES_DIR}")
    print(f"Папка вывода: {OUTPUT_DIR}")

    data_files, template_files = discover_files()
    if not data_files:
        print("\nНе найдено ни одного CSV/JSON файла в папке с данными.")
        return
    if not template_files:
        print("\nНе найдено ни одного HTML-шаблона в папке шаблонов.")
        return

    data_labels = [f"{p.name} ({p.suffix.lower()[1:]})" for p in data_files]
    template_labels = [p.name for p in template_files]

    print_menu("Доступные файлы с данными", data_labels)
    data_idx = select_index(data_labels, "\nВыберите файл данных (номер): ")
    selected_data_file = data_files[data_idx]

    print_menu("Доступные HTML-шаблоны", template_labels)
    tpl_idx = select_index(template_labels, "\nВыберите HTML-шаблон (номер): ")
    selected_template_file = template_files[tpl_idx]

    records = load_data_records(selected_data_file)
    if not records:
        print("\nВ выбранном файле нет записей для обработки.")
        return

    invoice_key = find_invoice_key(records)
    if invoice_key is None:
        print(
            "\nНе удалось определить поле invoice id автоматически.\n"
            "Ожидается столбец/ключ вроде: invoice_id, invoiceId, invoice-id или id."
        )
        return

    invoice_map = build_invoice_index(records, invoice_key)
    if not invoice_map:
        print(f"\nВ файле нет валидных значений invoice id в поле '{invoice_key}'.")
        return

    invoice_ids = sorted(invoice_map.keys())
    print_menu("Доступные чеки (invoice id)", invoice_ids)
    invoice_idx = select_index(invoice_ids, "\nВыберите invoice id (номер): ")
    selected_invoice_id = invoice_ids[invoice_idx]

    template_text = selected_template_file.read_text(encoding="utf-8")
    selected_record = invoice_map[selected_invoice_id]
    context = flatten_for_template(selected_record)
    context.setdefault("invoice_id", selected_invoice_id)

    html_text = render_template(template_text, context)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_file = OUTPUT_DIR / f"invoice_{selected_invoice_id}.pdf"

    HTML(string=html_text, base_url=str(selected_template_file.parent)).write_pdf(
        str(output_file),
        stylesheets=[CSS(string=build_font_css())],
    )

    print(f"\nPDF успешно создан: {output_file}")
    open_file_in_system_app(output_file)
    print("Файл открыт в системной программе.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nОперация отменена пользователем.")
