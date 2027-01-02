"""Global Blue Wisdom rewards, including the refreshed training board."""
from collections import Counter

from . import evaluate as ev
from . import wisdom_trial
from .mechanics import Color, tree_flat_bonus

# One payout after training, separate from the preview and from skill discounts.
BASE = {
    "speed": {"speed": 6, "power": 2},
    "stamina": {"stamina": 6, "guts": 2},
    "power": {"power": 6, "stamina": 2},
    "guts": {"speed": 1, "power": 1, "guts": 6},
    "wit": {"wit": 6},
}


def enabled(cfg):
    return wisdom_trial.enabled(cfg) and ev._c(cfg, "absorb", "blue_trial", True)


def use_observed_wait(cfg):
    # The replay compares this estimate to the original wait rule. Selected
    # activations overestimate what a random future board is likely to offer.
    return enabled(cfg) and ev._c(cfg, "absorb", "blue_observed_wait", False)


def ordinary(card):
    return not (card.is_ancestors or card.is_friend or card.card_type in ev.NON_RAINBOW_TYPES)


def hint_parts(card, state, cfg, available):
    """Discount, first access and fallback in weighted points for a single card."""
    if not card.hint_pool:
        # A known stat-only support already pays through BASE.
        fallback = 0 if card.hint_stats else ev.hint_value(card, state, cfg)[0]
        return 0., 0., fallback
    pool = [(sid, tags) for sid, tags in card.hint_pool
            if sid not in state.learned_skills and state.skill_hints.get(sid, 0) < ev.MAX_HINT_LEVEL]
    if not pool:
        return 0., 0., 0.
    # Preserve the denominator used in the discount calibration.
    n = len(pool) + bool(card.hint_stats)
    discount = unlock = 0.
    for sid, tags in pool:
        first = 0.
        if not state.skill_hints.get(sid, 0):
            first = ev.skill_relevance(tags, state, cfg) * ev._c(cfg, "hints", "unlock")
            if sid not in available:
                unlock += first
        discount += ev.skill_hint_value(sid, tags, card.hint_levels, state, cfg) - first
    return discount / n, unlock / n, 0.


def rewards(cmd, state, cfg):
    """Replace ordinary hint, bond and Passion terms on a successful Blue training.

    Before activation the visible icon still gets its ordinary share. Afterward the
    server marks all regular cards as hinting, so no original icon can be inferred.
    """
    from . import skills
    from .parse import default_master

    cards = [c for c in cmd.supports if ordinary(c)]
    group = next((c for c in cmd.supports if c.is_ancestors), None)
    bonus = state.blue_bonus or tree_flat_bonus(state.tree, state.crystals)
    stats = Counter()
    for c in cards:
        stats.update(BASE.get(c.card_type, {}))
    for k in stats:
        stats[k] += bonus.get(k, 0)
    sp = ev.blue_sp(cards, bonus.get("skill_pts", 0) if state.blue_bonus else state.sp_bonus_on_board)
    # Apply target taper after the training's own gains.
    combined = Counter(cmd.gains)
    combined.update(stats)
    raw = ev.gains_value(combined, state, cfg) - ev.gains_value(cmd.gains, state, cfg)
    parts = {"active": raw + sp * ev.sp_weight(state, cfg)}
    reasons = []
    if cards:
        reasons.append(f"Blue ≈ +{sum(stats.values())} stats, +{sp} SP from {len(cards)} support(s)")

    discount = unlock = fallback = 0.
    available = set()
    if any(c.hint_pool for c in cards):
        master = default_master()
        available = skills.offered(state, master) | skills.held_tiers(state, master)
    icons = 0 if state.activated_wisdom == Color.BLUE else sum(c.has_hint for c in cards)
    share = ev._c(cfg, "absorb", "blue_discount_share", .70)
    other = ev._c(cfg, "absorb", "blue_hint_value")
    for c in cards:
        d, u, f = hint_parts(c, state, cfg, available)
        normal = 1 / icons if icons and c.has_hint else 0
        discount += d * (normal + (1 - normal) * share)
        unlock += u * (normal + (1 - normal) * other)
        fallback += f * (normal + (1 - normal) * other)
    parts["hints"] = discount + fallback
    if unlock:
        parts["blue_unlock"] = unlock
    if discount:
        reasons.append(f"Skill discounts ≈ {discount:.1f} points, first access ≈ {unlock:.1f}")

    # Change of Pace gives +5 bond like a hint, but no ordinary hint or 20 SP.
    parts["bond"] = ev.supports_bond_value(cards + ([group] if group else []), state, cfg, blue=True)
    if group:
        # The event offers +4 SP, Speed or Stamina. The spent tree cannot take a shard.
        extra = max([4 * ev.sp_weight(state, cfg)] + [
            ev.gains_value({k: combined[k] + 4}, state, cfg)
            - ev.gains_value({k: combined[k]}, state, cfg) for k in ("speed", "stamina")])
        parts["blue_event"] = extra
        reasons.append("Progenitors gives Change of Pace")
        if ev.PURE_PASSION not in state.conditions:
            if state.goddess_outings_done is None and state.goddess_outing_open:
                chance = ev.pure_passion_chance(group.bond, cfg)
            else:
                chance = float(bool(state.goddess_outing_open or state.goddess_outings_done))
            passion = chance * ev.pure_passion_value(state, cfg)
            if passion:
                parts["pure_passion"] = passion
                reasons[-1] += f" and {chance:.0%} Pure Passion on success"
    return {k: v * (1 - cmd.fail_rate) for k, v in parts.items()}, reasons


def wait_per_card(state, cfg):
    """Typical value per ordinary support when waiting, excluding bond and group effects.

    407 ordinary supports across 195 Blue activations. Price observed raw rewards
    and the average discount forecast in the same units as today's options.
    """
    stat = sum(ev.stat_weight(k, state, cfg) for k in ev.STATS) / len(ev.STATS)
    share = ev._c(cfg, "absorb", "blue_discount_share", .70)
    return (26.64 * stat + 49.32 * ev.sp_weight(state, cfg) + 26.71 * share) * 195 / 407


def race_wait_value(state, cfg):
    """Value before the scheduled-race discount, on a typical future training."""
    return wait_per_card(state, cfg) * ev._c(cfg, "absorb", "blue_min_cards")
