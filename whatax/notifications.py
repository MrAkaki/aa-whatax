"""Notification dispatch: broadcast webhook + opt-in Discord DM, idempotent per record."""

import logging

from whatax.core.config import get_config
from whatax.core.timeutils import eve_now

logger = logging.getLogger(__name__)


def _send_webhook(message: str = "", *, embed=None) -> bool:
    """Send to the configured broadcast webhook. Returns True on dispatch."""
    config = get_config()
    url = config.broadcast_webhook_url
    if not url:
        logger.warning("whatax: no broadcast_webhook_url configured; skipping webhook")
        return False
    try:
        from dhooks_lite import Webhook

        hook = Webhook(url)
        hook.execute(content=message, embeds=[embed] if embed else None)
        return True
    except Exception:  # noqa: BLE001 - never let a notification break a task
        logger.exception("whatax: webhook dispatch failed")
        return False


def _send_dm(user, message: str) -> bool:
    """Opt-in Discord DM; degrades to no-op if the service/opt-in is absent."""
    from whatax.models import PlayerNotificationPref

    pref = PlayerNotificationPref.objects.filter(user=user, dm_opt_in=True).first()
    if pref is None:
        return False
    try:
        from allianceauth.services.modules.discord.models import DiscordUser

        discord_user = DiscordUser.objects.get(user=user)
        discord_user.send_message(content=message)
        return True
    except Exception:  # noqa: BLE001 - DM is best-effort; webhook is the guarantee
        logger.info("whatax: DM to user %s not delivered (service/opt-in unavailable)", user)
        return False


def _embed(title, description, *, color=0x1F8B4C, fields=None):
    from dhooks_lite import Embed

    embed = Embed(title=title, description=description, color=color)
    for name, value in (fields or []):
        embed.add_field(name=name, value=str(value), inline=True)
    return embed


def _dashboard_url() -> str:
    """Absolute URL to the user dashboard, falling back to the relative path."""
    from django.conf import settings
    from django.urls import reverse

    rel = reverse("whatax:index")
    base = (getattr(settings, "SITE_URL", "") or "").rstrip("/")
    return f"{base}{rel}" if base else rel


def _ore_amounts(extraction) -> str:
    """Markdown bullet list of the chunk's ore composition, falling back to the prior chunk."""
    ores = list(extraction.ores.select_related("ore_type").order_by("-volume_m3"))
    if ores:
        return "\n".join(f"• {o.ore_type}: {o.volume_m3:,.0f} m³" for o in ores)

    from whatax.models import ExtractionOre, MoonExtraction

    prior = (
        MoonExtraction.objects.filter(structure=extraction.structure, ores__isnull=False)
        .exclude(pk=extraction.pk)
        .order_by("-chunk_arrival_time")
        .first()
    )
    if prior is None:
        return "_composition unknown_"
    fallback = ExtractionOre.objects.filter(extraction=prior).select_related(
        "ore_type"
    ).order_by("-volume_m3")
    lines = "\n".join(f"• {o.ore_type}: {o.volume_m3:,.0f} m³" for o in fallback)
    return f"_approximate — from the previous chunk:_\n{lines}"


# --- Events -----------------------------------------------------------------


def notify_tax_due(record) -> bool:
    """Webhook + opt-in DM that an invoice was emitted (idempotent on notified_due_at)."""
    if record.notified_due_at is not None:
        return False
    config = get_config()
    pay_to = config.payment_corporation
    url = _dashboard_url()
    due = f"{record.due_date:%Y-%m-%d}" if record.due_date else "—"
    msg = (
        f"Tax invoice for **{record.user}** — {record.tax_period}: "
        f"{record.tax_due:,.2f} ISK (due {due}).\n\n"
        f"Review your invoice on the [dashboard]({url})."
    )
    embed = _embed(
        "Whale Tax — Tax Invoice",
        msg,
        color=0xE67E22,
        fields=[
            ("Period", record.tax_period),
            ("Amount", f"{record.tax_due:,.2f} ISK"),
            ("Due", due),
            ("Pay to", pay_to or "(unconfigured)"),
        ],
    )
    _send_webhook(embed=embed)
    _send_dm(record.user, msg)
    record.notified_due_at = eve_now()
    record.save(update_fields=["notified_due_at"])
    return True


def notify_payment_received(payment) -> bool:
    """DM-only notice that a payment was matched (idempotent on notified_at)."""
    if payment.notified_at is not None or payment.user is None:
        return False
    msg = f"Payment received from **{payment.user}**: {payment.amount:,.2f} ISK."
    _send_dm(payment.user, msg)
    payment.notified_at = eve_now()
    payment.save(update_fields=["notified_at"])
    return True


def notify_moon_pop(extraction) -> bool:
    """Webhook that a moon chunk was fractured (idempotent on notified_pop_at)."""
    if extraction.notified_pop_at is not None:
        return False
    description = (
        f"**{extraction.structure}** fractured — chunk ready to mine.\n\n"
        f"**Ore amounts:**\n{_ore_amounts(extraction)}"
    )
    _send_webhook(embed=_embed("Whale Tax — Moon Pop", description, color=0x9B59B6))
    extraction.notified_pop_at = eve_now()
    extraction.save(update_fields=["notified_pop_at"])
    return True


def notify_moon_dead(extraction) -> bool:
    """Webhook that a moon hit the dead threshold (idempotent on notified_dead_at)."""
    if extraction.notified_dead_at is not None:
        return False
    description = (
        f"**{extraction.structure}** has hit the dead threshold — the good ore is "
        "mined out.\n\nThere may be some left-overs, but you don't need to mine "
        "them unless you're already on grid."
    )
    if not _send_webhook(embed=_embed("Whale Tax — Moon Dead", description, color=0xC0392B)):
        return False  # leave notified_dead_at unset so the next sweep retries
    extraction.notified_dead_at = eve_now()
    extraction.save(update_fields=["notified_dead_at"])
    return True


def notify_belt_despawned(extraction) -> bool:
    """Webhook that a popped belt expired without going dead, with what was left."""
    from whatax.core import moons

    if extraction.notified_despawn_at is not None:
        return False
    fraction = extraction.dead_fraction
    mined_line = f"{fraction * 100:.1f}% of the good ore was mined.\n\n" if fraction is not None else ""
    left = moons.leftovers(extraction)
    if left:
        lines = "\n".join(
            f"• {o.ore_type}{'' if o.is_good_ore else ' (not good ore)'}: {v:,.0f} m³ left"
            for o, v in left
        )
    else:
        lines = "_nothing left_"
    description = (
        f"**{extraction.structure}** belt has despawned.\n\n{mined_line}"
        f"**Left-overs:**\n{lines}"
    )
    if not _send_webhook(embed=_embed("Whale Tax — Belt Despawned", description, color=0x7F8C8D)):
        return False
    extraction.notified_despawn_at = eve_now()
    extraction.save(update_fields=["notified_despawn_at"])
    return True


def notify_moon_jackpot(extraction, jackpot_units: dict) -> bool:
    """Extra webhook when jackpot ore is found in a belt (idempotent on notified_jackpot_at).

    ``jackpot_units`` maps jackpot ore type ID -> units mined so far (see moons.jackpot_mined).
    """
    from eveuniverse.models import EveType

    from whatax.core import moons

    if extraction.notified_jackpot_at is not None:
        return False
    names = {t.id: t.name for t in EveType.objects.filter(id__in=jackpot_units)}
    lines = "\n".join(
        f"• {names.get(t, t)}: {units:,} units mined so far"
        for t, units in sorted(jackpot_units.items(), key=lambda kv: kv[1], reverse=True)
    )
    despawn = int(moons.despawn_time(extraction).timestamp())
    description = (
        f"💎 **{extraction.structure}** popped a **JACKPOT** belt!\n\n"
        "Every moon ore in a jackpot belt is the top-tier variant (Glistening, Shimmering, "
        "Twinkling, Glowing or Shining), which reprocesses for **+100% yield** — roughly "
        "double the minerals of standard ore.\n\n"
        f"**Jackpot ore seen in the mining ledger:**\n{lines}\n\n"
        f"Belt despawns <t:{despawn}:R> — get everyone on grid!"
    )
    if not _send_webhook(embed=_embed("Whale Tax — JACKPOT Moon", description, color=0xF1C40F)):
        return False
    extraction.notified_jackpot_at = eve_now()
    extraction.save(update_fields=["notified_jackpot_at"])
    return True
