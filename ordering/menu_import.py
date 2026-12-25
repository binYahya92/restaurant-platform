import csv
import io
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

# Messages are in the owner's language (see ordering/staff_language.py).
from django.utils.translation import gettext as _

MAX_ROWS = 500
MAX_BYTES = 2 * 1024 * 1024
MAX_DESCRIPTION_LENGTH = 1000  # same as MenuItem.description (models.py)

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

ALIASES = {
    "category": {"category", "section", "group", "القسم", "الفئة"},
    "name": {"name", "item", "title", "الاسم", "الصنف"},
    "description": {"description", "desc", "details", "الوصف"},
    "price": {"price", "cost", "السعر"},
    # Optional Arabic versions. Column titles are compared after lower-casing and
    # turning "_" and "-" into spaces, so "name_ar" and "Name (Arabic)" both work.
    "category_ar": {"category ar", "category (arabic)", "arabic category", "القسم بالعربي", "القسم بالعربية"},
    "name_ar": {"name ar", "name (arabic)", "arabic name", "الاسم بالعربي", "الاسم بالعربية"},
    "description_ar": {"description ar", "description (arabic)", "arabic description", "الوصف بالعربي", "الوصف بالعربية"},
    # Optional: the option groups this dish asks, by name, separated by commas ("Spice level, Extras").
    "options": {"options", "option groups", "add ons", "addons", "الخيارات", "الإضافات"},
}

# The optional second sheet of an Excel file, named "Options": one row per choice.
OPTION_SHEET_NAMES = {"options", "option groups", "add ons", "addons", "الخيارات", "الإضافات"}
OPTION_ALIASES = {
    "group": {"group", "option group", "question", "المجموعة"},
    "rule": {"rule", "required", "type", "مطلوب", "النوع"},
    "max": {"up to", "max", "pick up to", "choose up to", "حتى", "الحد"},
    "choice": {"choice", "option", "name", "الخيار", "الاختيار"},
    "price": {"price", "extra price", "extra", "السعر"},
    "group_ar": {"group ar", "group (arabic)", "arabic group", "المجموعة بالعربي", "المجموعة بالعربية"},
    "choice_ar": {"choice ar", "choice (arabic)", "arabic choice", "الخيار بالعربي", "الخيار بالعربية"},
}
MAX_OPTION_ROWS = 500
MAX_GROUP_CHOICES = 20  # same as models.MAX_GROUP_CHOICES
REQUIRED_WORDS = {"required", "yes", "y", "must", "true", "1", "مطلوب", "نعم"}
OPTIONAL_WORDS = {"optional", "no", "n", "false", "0", "", "اختياري", "لا"}

# The text fields of a row. Arabic ones are optional and may be missing from older drafts.
ARABIC_FIELDS = ("category_ar", "name_ar", "description_ar")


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


def _sheet_rows(sheet, limit):
    table = []
    for row in sheet.iter_rows(values_only=True):
        table.append(["" if c is None else _cell_text(c) for c in row])
        if len(table) > limit + 10:
            break
    return table


def _cell_text(value):
    # Excel keeps 1 as 1.0 or 1; show whole numbers without ".0".
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _xlsx_tables(data):
    """(the first sheet's rows, the Options sheet's rows or None)."""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ImportFileError(_("Excel files aren't supported on this server yet. Please save the file as CSV."))
    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        table = _sheet_rows(book.worksheets[0], MAX_ROWS)
        options = None
        for sheet in book.worksheets[1:]:
            if _title(sheet.title) in OPTION_SHEET_NAMES:
                options = _sheet_rows(sheet, MAX_OPTION_ROWS)
                break
        book.close()
    except Exception:
        raise ImportFileError(_("We couldn't read that Excel file. Try saving it again, or save it as CSV."))
    return table, options


def _xlsx_table(data):
    return _xlsx_tables(data)[0]


def _clean(text):
    return " ".join(str(text).split())


def _title(cell):
    """A column title in a form we can compare: 'Name_AR ' -> 'name ar'."""
    text = str(cell).lstrip("\ufeff").lower().replace("_", " ").replace("-", " ")
    return _clean(text)


def _rows_from_table(table):
    table = [r for r in table if any(str(c).strip() for c in r)]
    if not table:
        raise ImportFileError(_("The file is empty."))
    header = [_title(c) for c in table[0]]
    index = {}
    for field, names in ALIASES.items():
        for pos, title in enumerate(header):
            if title in names:
                index[field] = pos
                break
    missing = [f for f in ("name", "price") if f not in index]
    if missing:
        raise ImportFileError(
            _("The first row must hold the column titles: category, name, description, price. Missing: %(missing)s.")
            % {"missing": ", ".join(missing)}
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
            "category_ar": _clean(cell(raw, "category_ar")),
            "name_ar": _clean(cell(raw, "name_ar")),
            "description_ar": cell(raw, "description_ar"),
            "options": _clean(cell(raw, "options")),
        })
    if not rows:
        raise ImportFileError(_("No menu items were found below the column titles."))
    if len(rows) > MAX_ROWS:
        raise ImportFileError(_("That file has more than %(n)s items. Please split it into smaller files.") % {"n": MAX_ROWS})
    return rows


def read_rows(data, filename):
    return read_file(data, filename)[0]


def read_file(data, filename):
    """(dish rows, option rows). Option rows come from an Excel file's "Options" sheet; [] otherwise."""
    if len(data) > MAX_BYTES:
        raise ImportFileError(_("The file is larger than 2 MB."))
    lowered = (filename or "").lower()
    options = None
    if lowered.endswith(".csv"):
        table = _csv_table(data)
    elif lowered.endswith(".xlsx"):
        table, options = _xlsx_tables(data)
    else:
        raise ImportFileError(_("Please upload a .csv or .xlsx file."))
    return _rows_from_table(table), _option_rows_from_table(options) if options else []


def _option_rows_from_table(table):
    """One dict per choice. A blank group cell continues the group above (like categories)."""
    table = [r for r in table if any(str(c).strip() for c in r)]
    if len(table) < 2:
        return []
    header = [_title(c) for c in table[0]]
    index = {}
    for field, names in OPTION_ALIASES.items():
        for pos, title in enumerate(header):
            if title in names and pos not in index.values():
                index[field] = pos
                break
    missing = [f for f in ("group", "choice") if f not in index]
    if missing:
        raise ImportFileError(
            'The Options sheet\'s first row must hold the column titles: group, rule, up to, choice, price. Missing: '
            + ", ".join(missing) + "."
        )

    def cell(row, field):
        pos = index.get(field)
        return str(row[pos]).strip() if pos is not None and pos < len(row) else ""

    rows = []
    last = {"group": "", "rule": "", "max": "", "group_ar": ""}
    for raw in table[1:]:
        group = _clean(cell(raw, "group"))
        if group:
            # A new group starts: its rule and "up to" come from this row.
            last = {"group": group, "rule": cell(raw, "rule"), "max": cell(raw, "max"),
                    "group_ar": _clean(cell(raw, "group_ar"))}
        rows.append({
            "group": last["group"],
            "rule": last["rule"],
            "max": last["max"],
            "group_ar": last["group_ar"],
            "choice": _clean(cell(raw, "choice")),
            "price": cell(raw, "price"),
            "choice_ar": _clean(cell(raw, "choice_ar")),
        })
    if len(rows) > MAX_OPTION_ROWS:
        raise ImportFileError(_("The Options sheet has more than %(n)s rows. Please split it into smaller files.") % {"n": MAX_OPTION_ROWS})
    return rows


def split_group_names(text):
    """ "Spice level, Extras" -> ["Spice level", "Extras"]. Arabic commas and semicolons work too."""
    parts = re.split(r"[,،;؛]", text or "")
    names = []
    for part in parts:
        name = _clean(part)
        if name and name.lower() not in {n.lower() for n in names}:
            names.append(name)
    return names


def option_groups_from_rows(option_rows):
    """Group the Options sheet's rows: [{name, name_ar, required, max, choices: [...], errors: [...]}].

    Errors are written in the owner's words; a group with errors blocks the import.
    """
    groups = {}
    for row in option_rows:
        name = row["group"]
        key = name.lower()
        if key not in groups:
            groups[key] = {"name": name, "name_ar": row.get("group_ar", ""), "rule": row.get("rule", ""),
                           "max": row.get("max", ""), "choices": [], "errors": []}
        group = groups[key]
        choice_errors = []
        if not row["choice"]:
            choice_errors.append(_("Choice name is missing."))
        elif len(row["choice"]) > 80:
            choice_errors.append(_("Choice name is longer than 80 characters."))
        elif row["choice"].lower() in {c["name"].lower() for c in group["choices"]}:
            choice_errors.append(_('"%(name)s" is listed twice.') % {"name": row["choice"]})
        raw_price = str(row.get("price", "")).strip()
        price = parse_price(raw_price) if raw_price else Decimal("0.00")
        if price is None:
            choice_errors.append(_('Price "%(price)s" isn\'t a valid amount.') % {"price": raw_price})
        if len(row.get("choice_ar", "")) > 80:
            choice_errors.append(_("Arabic choice name is longer than 80 characters."))
        group["choices"].append({"name": row["choice"], "name_ar": row.get("choice_ar", ""),
                                 "price": price, "price_text": raw_price, "errors": choice_errors})

    result = []
    for group in groups.values():
        errors = group["errors"]
        if not group["name"]:
            errors.append(_("Group name is missing on the first row."))
        elif len(group["name"]) > 80:
            errors.append(_("Group name is longer than 80 characters."))
        if len(group["name_ar"]) > 80:
            errors.append(_("Arabic group name is longer than 80 characters."))
        rule = _title(group["rule"])
        if rule in REQUIRED_WORDS:
            required = True
        elif rule in OPTIONAL_WORDS:
            required = False
        else:
            required = False
            errors.append(_('Rule "%(rule)s" should be "required" or "optional".') % {"rule": group["rule"]})
        count = len(group["choices"])
        max_text = str(group["max"]).strip().translate(DIGITS)
        if not max_text:
            # Blank: pick one when required, any number when optional.
            max_choices = 1 if required else max(1, min(count, MAX_GROUP_CHOICES))
        elif max_text.isdigit() and 1 <= int(max_text) <= MAX_GROUP_CHOICES:
            max_choices = int(max_text)
        else:
            max_choices = 1
            errors.append(_('"Up to" should be a whole number from 1 to %(n)s.') % {"n": MAX_GROUP_CHOICES})
        for choice in group["choices"]:
            for e in choice["errors"]:
                errors.append(f'{choice["name"] or _("(no name)")}: {e}')
        result.append({"name": group["name"], "name_ar": group["name_ar"], "required": required,
                       "max": max_choices, "choices": group["choices"], "errors": errors})
    return result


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
            "category_ar": _clean(post.get(f"category_ar_{i}", "")),
            "name_ar": _clean(post.get(f"name_ar_{i}", "")),
            "description_ar": post.get(f"description_ar_{i}", "").strip(),
            "options": _clean(post.get(f"options_{i}", "")),
        }
        if not (row["category"] or row["name"] or row["description"] or row["price"]
                or row["name_ar"] or row["description_ar"]):
            continue
        rows.append(row)
    return rows


def validate_rows(rows, known_groups=None):
    """known_groups: lower-case names of option groups the dishes may name (the restaurant's
    groups plus the file's Options sheet). None skips that check."""
    results = []
    seen = {}
    for pos, row in enumerate(rows):
        errors = []
        warnings = []
        if known_groups is not None:
            for group_name in split_group_names(row.get("options", "")):
                if group_name.lower() not in known_groups:
                    errors.append(_('Unknown option group "%(name)s". Add it to the Options sheet, '
                                    "or on the Options page first.") % {"name": group_name})
        name = row["name"].strip()
        category = row["category"].strip()
        if not name:
            errors.append(_("Name is missing."))
        elif len(name) > 100:
            errors.append(_("Name is longer than 100 characters."))
        if not category:
            errors.append(_("Category is missing."))
        elif len(category) > 100:
            errors.append(_("Category is longer than 100 characters."))

        if len(row.get("name_ar", "")) > 100:
            errors.append(_("Arabic name is longer than 100 characters."))
        if len(row.get("category_ar", "")) > 100:
            errors.append(_("Arabic category is longer than 100 characters."))
        if len(row.get("description", "")) > MAX_DESCRIPTION_LENGTH:
            errors.append(_("Description is longer than %(n)s characters.") % {"n": MAX_DESCRIPTION_LENGTH})
        if len(row.get("description_ar", "")) > MAX_DESCRIPTION_LENGTH:
            errors.append(_("Arabic description is longer than %(n)s characters.") % {"n": MAX_DESCRIPTION_LENGTH})

        raw_price = str(row["price"]).strip()
        price = parse_price(raw_price)
        if not raw_price:
            errors.append(_("Price is missing."))
        elif price is None:
            errors.append(_("Price isn't a valid amount."))
        elif price <= 0:
            errors.append(_("Price must be more than 0."))
        elif price > 200:
            warnings.append(_("Price is very high. Please check it."))

        if name and category:
            key = (category.lower(), name.lower())
            if key in seen:
                errors.append(_("Same item as row %(n)s.") % {"n": seen[key] + 1})
            else:
                seen[key] = pos
        results.append({"errors": errors, "warnings": warnings})
    return results


def apply_option_groups(restaurant, groups):
    """Add new option groups and choices, update existing ones (matched by name). Nothing is deleted.

    Returns (added, updated) counts of groups. Call inside a transaction.
    """
    from .models import OptionChoice, OptionGroup

    arabic = restaurant.arabic_enabled
    added = updated = 0
    existing = {g.name.lower(): g for g in restaurant.option_groups.all()}
    next_sort = max([g.sort_order for g in existing.values()], default=0) + 1
    for data in groups:
        group = existing.get(data["name"].lower())
        if group is None:
            group = OptionGroup.objects.create(
                restaurant=restaurant, name=data["name"], name_ar=data["name_ar"] if arabic else "",
                required=data["required"], max_choices=data["max"], sort_order=next_sort,
            )
            next_sort += 1
            existing[group.name.lower()] = group
            added += 1
        else:
            group.required = data["required"]
            group.max_choices = data["max"]
            if arabic and data["name_ar"]:
                group.name_ar = data["name_ar"]  # a blank cell keeps Arabic already saved
            group.save()
            updated += 1
        choices = {c.name.lower(): c for c in group.choices.all()}
        next_choice = max([c.sort_order for c in choices.values()], default=0) + 1
        for c in data["choices"]:
            choice = choices.get(c["name"].lower())
            if choice is None:
                OptionChoice.objects.create(group=group, name=c["name"], name_ar=c["name_ar"] if arabic else "",
                                            price=c["price"], sort_order=next_choice)
                next_choice += 1
            else:
                choice.price = c["price"]
                if arabic and c["name_ar"]:
                    choice.name_ar = c["name_ar"]
                choice.save()
    return added, updated


def apply_rows(restaurant, rows, mark_missing=False, option_groups=()):
    """Add new items and update existing ones. Nothing is ever deleted.

    option_groups: the file's Options sheet, from option_groups_from_rows (already checked).
    A dish row's options cell, when filled in, sets exactly which groups that dish asks;
    a blank cell leaves the dish's groups as they are.
    """
    from django.db import transaction

    from .models import MenuCategory, MenuItem

    added = updated = marked = 0
    groups_added = groups_updated = 0
    seen_ids = set()
    with transaction.atomic():
        if option_groups:
            groups_added, groups_updated = apply_option_groups(restaurant, option_groups)
        groups_by_name = {g.name.lower(): g for g in restaurant.option_groups.all()}
        categories = {c.name.lower(): c for c in restaurant.categories.all()}
        next_sort = max([c.sort_order for c in categories.values()], default=0) + 1
        for row in rows:
            cat_name = _clean(row["category"])
            # Arabic columns are ignored when Arabic is off for this restaurant.
            arabic = restaurant.arabic_enabled
            cat_ar = _clean(row.get("category_ar", "")) if arabic else ""
            category = categories.get(cat_name.lower())
            if category is None:
                category = MenuCategory.objects.create(
                    restaurant=restaurant, name=cat_name, name_ar=cat_ar, sort_order=next_sort
                )
                next_sort += 1
                categories[cat_name.lower()] = category
            elif cat_ar and category.name_ar != cat_ar:
                category.name_ar = cat_ar
                category.save(update_fields=["name_ar"])

            name = _clean(row["name"])
            price = parse_price(row["price"])
            description = row["description"].strip()
            name_ar = _clean(row.get("name_ar", "")) if arabic else ""
            description_ar = row.get("description_ar", "").strip() if arabic else ""
            item = MenuItem.objects.filter(category=category, name__iexact=name).first()
            if item:
                item.price = price
                # A blank cell never wipes text already saved; it only fills in or replaces.
                if description:
                    item.description = description
                if name_ar:
                    item.name_ar = name_ar
                if description_ar:
                    item.description_ar = description_ar
                item.available = bool(row["available"])
                item.hidden = False  # listed in the file, so it belongs on the menu again
                item.save()
                updated += 1
            else:
                item = MenuItem.objects.create(
                    category=category, name=name, description=description,
                    name_ar=name_ar, description_ar=description_ar,
                    price=price, available=bool(row["available"]),
                )
                added += 1
            seen_ids.add(item.pk)
            names = split_group_names(row.get("options", ""))
            if names:
                item.option_groups.set([groups_by_name[n.lower()] for n in names if n.lower() in groups_by_name])

        if mark_missing:
            marked = (
                MenuItem.objects.filter(category__restaurant=restaurant, available=True)
                .exclude(pk__in=seen_ids)
                .update(available=False)
            )

    text = _("%(added)s added, %(updated)s updated") % {"added": added, "updated": updated}
    if mark_missing:
        text += ", " + _("%(n)s marked sold out") % {"n": marked}
    if groups_added or groups_updated:
        text += "; " + _("option groups: %(added)s added, %(updated)s updated") % {
            "added": groups_added, "updated": groups_updated}
    return {"added": added, "updated": updated, "marked": marked, "text": text,
            "groups_added": groups_added, "groups_updated": groups_updated}