import csv
import io
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MAX_ROWS = 500
MAX_BYTES = 2 * 1024 * 1024

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

ALIASES = {
    "category": {"category", "section", "group", "القسم", "الفئة"},
    "name": {"name", "item", "title", "الاسم", "الصنف"},
    "description": {"description", "desc", "details", "الوصف"},
    "price": {"price", "cost", "السعر"},
}


class ImportFileError(Exception):
    pass


def parse_price(value):
    """Turn text like '$12.99', '12,99' or '1.299,50' into a Decimal with 2 places, or None."""
    if value is None:
        return None
    text = str(value).strip().translate(DIGITS)
    text = text.replace("٫", ".").replace("٬", ",")
    if "-" in text:
        return None
    text = re.sub(r"[^\d.,]", "", text)
    if not re.search(r"\d", text):
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        if re.fullmatch(r"\d+,\d{1,2}", text):
            text = text.replace(",", ".")
        else:
            text = text.replace(",", "")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount >= Decimal("1000000"):
        return None
    return amount


def _csv_table(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [list(r) for r in csv.reader(io.StringIO(text), dialect)]


def _xlsx_table(data):
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ImportFileError("Excel files aren't supported on this server yet. Please save the file as CSV.")
    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = book.worksheets[0]
        table = []
        for row in sheet.iter_rows(values_only=True):
            table.append(["" if c is None else str(c) for c in row])
            if len(table) > MAX_ROWS + 10:
                break
        book.close()
    except Exception:
        raise ImportFileError("We couldn't read that Excel file. Try saving it again, or save it as CSV.")
    return table


def _clean(text):
    return " ".join(str(text).split())


def _rows_from_table(table):
    table = [r for r in table if any(str(c).strip() for c in r)]
    if not table:
        raise ImportFileError("The file is empty.")
    header = [str(c).strip().lower().lstrip("\ufeff") for c in table[0]]
    index = {}
    for field, names in ALIASES.items():
        for pos, title in enumerate(header):
            if title in names:
                index[field] = pos
                break
    missing = [f for f in ("name", "price") if f not in index]
    if missing:
        raise ImportFileError(
            "The first row must hold the column titles: category, name, description, price. Missing: "
            + ", ".join(missing) + "."
        )

    def cell(row, field):
        pos = index.get(field)
        return str(row[pos]).strip() if pos is not None and pos < len(row) else ""

    rows = []
    last_category = ""
    for raw in table[1:]:
        category = _clean(cell(raw, "category")) or last_category
        last_category = category
        rows.append({
            "category": category,
            "name": _clean(cell(raw, "name")),
            "description": cell(raw, "description"),
            "price": cell(raw, "price"),
            "available": True,
        })
    if not rows:
        raise ImportFileError("No menu items were found below the column titles.")
    if len(rows) > MAX_ROWS:
        raise ImportFileError(f"That file has more than {MAX_ROWS} items. Please split it into smaller files.")
    return rows


def read_rows(data, filename):
    if len(data) > MAX_BYTES:
        raise ImportFileError("The file is larger than 2 MB.")
    lowered = (filename or "").lower()
    if lowered.endswith(".csv"):
        table = _csv_table(data)
    elif lowered.endswith(".xlsx"):
        table = _xlsx_table(data)
    else:
        raise ImportFileError("Please upload a .csv or .xlsx file.")
    return _rows_from_table(table)


def rows_from_post(post):
    """Rebuild the draft rows from the review form. Removed and fully blank rows are dropped."""
    try:
        count = max(0, min(int(post.get("count", 0)), MAX_ROWS + 20))
    except (TypeError, ValueError):
        count = 0
    rows = []
    for i in range(count):
        if post.get(f"remove_{i}"):
            continue
        row = {
            "category": _clean(post.get(f"category_{i}", "")),
            "name": _clean(post.get(f"name_{i}", "")),
            "description": post.get(f"description_{i}", "").strip(),
            "price": post.get(f"price_{i}", "").strip(),
            "available": post.get(f"available_{i}") == "on",
        }
        if not (row["category"] or row["name"] or row["description"] or row["price"]):
            continue
        rows.append(row)
    return rows


def validate_rows(rows):
    results = []
    seen = {}
    for pos, row in enumerate(rows):
        errors = []
        warnings = []
        name = row["name"].strip()
        category = row["category"].strip()
        if not name:
            errors.append("Name is missing.")
        elif len(name) > 100:
            errors.append("Name is longer than 100 characters.")
        if not category:
            errors.append("Category is missing.")
        elif len(category) > 100:
            errors.append("Category is longer than 100 characters.")

        raw_price = str(row["price"]).strip()
        price = parse_price(raw_price)
        if not raw_price:
            errors.append("Price is missing.")
        elif price is None:
            errors.append("Price isn't a valid amount.")
        elif price <= 0:
            errors.append("Price must be more than 0.")
        elif price > 200:
            warnings.append("Price is very high. Please check it.")

        if name and category:
            key = (category.lower(), name.lower())
            if key in seen:
                errors.append(f"Same item as row {seen[key] + 1}.")
            else:
                seen[key] = pos
        results.append({"errors": errors, "warnings": warnings})
    return results


def apply_rows(restaurant, rows, mark_missing=False):
    """Add new items and update existing ones. Nothing is ever deleted."""
    from django.db import transaction

    from .models import MenuCategory, MenuItem

    added = updated = marked = 0
    seen_ids = set()
    with transaction.atomic():
        categories = {c.name.lower(): c for c in restaurant.categories.all()}
        next_sort = max([c.sort_order for c in categories.values()], default=0) + 1
        for row in rows:
            cat_name = _clean(row["category"])
            category = categories.get(cat_name.lower())
            if category is None:
                category = MenuCategory.objects.create(
                    restaurant=restaurant, name=cat_name, sort_order=next_sort
                )
                next_sort += 1
                categories[cat_name.lower()] = category

            name = _clean(row["name"])
            price = parse_price(row["price"])
            description = row["description"].strip()
            item = MenuItem.objects.filter(category=category, name__iexact=name).first()
            if item:
                item.price = price
                if description:
                    item.description = description
                item.available = bool(row["available"])
                item.save()
                updated += 1
            else:
                item = MenuItem.objects.create(
                    category=category, name=name, description=description,
                    price=price, available=bool(row["available"]),
                )
                added += 1
            seen_ids.add(item.pk)

        if mark_missing:
            marked = (
                MenuItem.objects.filter(category__restaurant=restaurant, available=True)
                .exclude(pk__in=seen_ids)
                .update(available=False)
            )

    text = f"{added} added, {updated} updated"
    if mark_missing:
        text += f", {marked} marked sold out"
    return {"added": added, "updated": updated, "marked": marked, "text": text}