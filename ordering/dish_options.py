"""Add-ons and options in the cart: checking a customer's choices for a dish.

A cart line is stored in the session under a key:
  "12"          dish 12 with no choices (the same as before options existed,
                so carts saved before this change keep working)
  "12:5.9.14"   dish 12 with choices 5, 9 and 14 (sorted, so the same choices
                always make the same line)
The same dish with different choices is a separate line.
"""
from decimal import Decimal

from django.utils.translation import gettext as _

MAX_CHOICES_PER_LINE = 60


def make_key(item_id, choice_ids=()):
    ids = sorted({int(c) for c in choice_ids})
    return f"{int(item_id)}:{'.'.join(str(c) for c in ids)}" if ids else str(int(item_id))


def parse_key(key):
    """(item_id, [choice ids]) or None when the key is not one we made."""
    head, _sep, tail = str(key).partition(":")
    try:
        item_id = int(head)
        choice_ids = [int(c) for c in tail.split(".")] if tail else []
    except ValueError:
        return None
    if len(choice_ids) > MAX_CHOICES_PER_LINE or len(set(choice_ids)) != len(choice_ids):
        return None
    return item_id, choice_ids


def groups_for(item):
    """The dish's option groups in the owner's order, each with its choices.

    Uses prefetched data when the caller loaded it (prefetch_related("option_groups__choices")).
    """
    return list(item.option_groups.all())


def check_choices(item, choice_ids):
    """Check the customer's choices for one dish.

    Returns (choices, errors): choices in display order (group order, then choice order),
    and a list of messages for the customer. Errors mean the dish can't be added like this.
    """
    groups = groups_for(item)
    by_id = {}
    for group in groups:
        for choice in group.choices.all():
            by_id[choice.pk] = (group, choice)

    errors = []
    picked = {}
    for cid in choice_ids:
        found = by_id.get(int(cid))
        if found is None:
            # Not a choice of this dish (deleted, moved, or someone typed it in).
            errors.append(_("One of your choices is no longer available. Please choose again."))
            continue
        group, choice = found
        if not choice.available:
            errors.append(_("%(choice)s is sold out. Please choose something else.") % {"choice": choice.display_name})
            continue
        picked.setdefault(group.pk, []).append(choice)

    ordered = []
    for group in groups:
        chosen = picked.get(group.pk, [])
        if group.required and not chosen:
            errors.append(_("Please choose: %(group)s.") % {"group": group.display_name})
        if len(chosen) > group.max_choices:
            errors.append(_("%(group)s: choose up to %(count)s.") % {"group": group.display_name, "count": group.max_choices})
        ordered.extend(sorted(chosen, key=lambda c: (c.sort_order, c.pk)))
    # One message per problem is enough.
    return ordered, list(dict.fromkeys(errors))


def extras_total(choices):
    return sum((c.price for c in choices), Decimal("0.00"))


def can_be_ordered(item):
    """False when a required group has every choice sold out, so the dish can't be ordered at all."""
    for group in groups_for(item):
        if group.required and not any(c.available for c in group.choices.all()):
            return False
    return True


def menu_data(item):
    """What the menu's choice panel needs to draw one dish's questions (sent as JSON)."""
    return {
        "id": item.pk,
        "name": item.display_name,
        "price": f"{item.price:.2f}",
        "groups": [
            {
                "id": group.pk,
                "name": group.display_name,
                "required": group.required,
                "max": group.max_choices,
                "choices": [
                    {"id": c.pk, "name": c.display_name, "price": f"{c.price:.2f}", "available": c.available}
                    for c in group.choices.all()
                ],
            }
            for group in groups_for(item)
        ],
    }
