"""Mobile admin dashboard, installable as a PWA.

A dense, phone-sized read-out of what the station is doing right now, plus the
handful of actions worth having on a phone: suspending, resuming and deleting
rotators and stop sets. Everything here is deliberately small enough to render
on a 375pt-wide screen without horizontal scrolling.
"""

import datetime

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.http import require_POST

from constance import config

from .constants import COLORS_DICT, PROTOCOL_VERSION
from .models import Asset, ClientLogEntry, Rotator, Stopset
from .schedule_sync import last_synced_at
from .slot_stats import dj_rollup, slots_payload
from .utils import schedule_timezone


# Rotators/stop sets that can't contribute audio are the thing most worth catching early
EXPIRING_SOON = datetime.timedelta(days=2)
RECENT_ACTIVITY_LIMIT = 25
ACTIVITY_WINDOW = datetime.timedelta(hours=24)


def has_dashboard_access(user):
    return user.is_authenticated and (user.is_superuser or user.has_perm("tomato.change_rotator"))


def dashboard_access_required(view):
    def wrapped(request, *args, **kwargs):
        if not has_dashboard_access(request.user):
            return HttpResponseForbidden()
        return view(request, *args, **kwargs)

    return wrapped


def _airing_q(prefix="", now=None):
    """Mirror of EligibleToAirQuerySet's airing window, usable across a relation."""
    now = now or timezone.now()

    def field(name):
        return f"{prefix}{name}"

    return (
        Q(**{field("enabled"): True})
        & (Q(**{field("begin__isnull"): True}) | Q(**{field("begin__lte"): now}))
        & (Q(**{field("end__isnull"): True}) | Q(**{field("end__gte"): now}))
    )


def _asset_totals():
    # Aliases are prefixed because an aggregate named after a real field shadows it
    # inside the other aggregates' filters
    live = Q(status=Asset.Status.READY, archived=False)
    counts = Asset.objects.aggregate(
        n_total=Count("id"),
        n_ready=Count("id", filter=live),
        n_archived=Count("id", filter=Q(archived=True)),
        n_processing=Count("id", filter=~Q(status=Asset.Status.READY)),
        sum_duration=Sum("duration", filter=live),
        sum_filesize=Sum("filesize", filter=live),
    )
    return {
        "total": counts["n_total"],
        "ready": counts["n_ready"],
        "archived": counts["n_archived"],
        "processing": counts["n_processing"],
        "duration": round((counts["sum_duration"] or datetime.timedelta(0)).total_seconds()),
        # filesize defaults to -1 on unprocessed rows, so clamp
        "filesize": max(counts["sum_filesize"] or 0, 0),
        "eligible": Asset.objects.filter(archived=False, status=Asset.Status.READY).eligible_to_air().count(),
    }


def _rotators():
    airing = _airing_q("assets__")
    rotators = Rotator.objects.annotate(
        num_assets=Count("assets", filter=Q(assets__archived=False), distinct=True),
        num_eligible=Count(
            "assets",
            filter=Q(assets__archived=False, assets__status=Asset.Status.READY) & airing,
            distinct=True,
        ),
        num_archived=Count("assets", filter=Q(assets__archived=True), distinct=True),
        num_stopsets=Count("stopsets", distinct=True),
    ).order_by("name")
    return [
        {
            "id": rotator.id,
            "name": rotator.name,
            "color": COLORS_DICT[rotator.color]["value"],
            "enabled": rotator.enabled,
            "single_play": rotator.is_single_play,
            "evenly_cycle": rotator.evenly_cycle,
            "assets": rotator.num_assets,
            "eligible": rotator.num_eligible,
            "archived": rotator.num_archived,
            "stopsets": rotator.num_stopsets,
            # A rotator that is on, in a stop set, and has nothing to play is dead air
            "starved": rotator.enabled and rotator.num_eligible == 0,
        }
        for rotator in rotators
    ]


def _stopsets():
    airing_assets = _airing_q("rotators__assets__")
    stopsets = Stopset.objects.annotate(
        num_rotators=Count("rotators", distinct=True),
        num_eligible=Count(
            "rotators__assets",
            filter=Q(rotators__assets__archived=False, rotators__assets__status=Asset.Status.READY) & airing_assets,
            distinct=True,
        ),
    ).order_by("name")
    now = timezone.now()
    return [
        {
            "id": stopset.id,
            "name": stopset.name,
            "enabled": stopset.enabled,
            "airing": stopset.is_eligible_to_air(now),
            "rotators": stopset.num_rotators,
            "eligible": stopset.num_eligible,
            "weight": round(float(stopset.weight), 2),
            "starved": stopset.enabled and stopset.num_eligible == 0,
        }
        for stopset in stopsets
    ]


def _activity(now):
    since = now - ACTIVITY_WINDOW
    window = ClientLogEntry.objects.filter(created_at__gte=since)
    by_type = dict(window.values_list("type").annotate(n=Count("id")))
    recent = ClientLogEntry.objects.select_related("created_by").order_by("-created_at")[:RECENT_ACTIVITY_LIMIT]
    return {
        "window_hours": round(ACTIVITY_WINDOW.total_seconds() / 3600),
        "played_assets": by_type.get(ClientLogEntry.Type.PLAYED_ASSET, 0),
        "skipped_assets": by_type.get(ClientLogEntry.Type.SKIPPED_ASSET, 0),
        "played_stopsets": by_type.get(ClientLogEntry.Type.PLAYED_STOPSET, 0),
        "skipped_stopsets": by_type.get(ClientLogEntry.Type.SKIPPED_STOPSET, 0),
        "overdue": by_type.get(ClientLogEntry.Type.OVERDUE, 0),
        "errors": by_type.get(ClientLogEntry.Type.INTERNAL_ERROR, 0),
        "logins": by_type.get(ClientLogEntry.Type.LOGGED_IN, 0),
        "recent": [
            {
                "at": timezone.localtime(entry.created_at).isoformat(timespec="seconds"),
                "user": entry.created_by.username if entry.created_by else "—",
                "type": entry.type,
                "category": entry.category(),
                "description": entry.description,
            }
            for entry in recent
        ],
    }


def _expiring(now):
    soon = now + EXPIRING_SOON
    qs = (
        Asset.objects.filter(archived=False, status=Asset.Status.READY, enabled=True, end__isnull=False)
        .filter(end__gte=now, end__lte=soon)
        .order_by("end")[:10]
    )
    return [{"id": a.id, "name": a.name, "end": timezone.localtime(a.end).isoformat(timespec="minutes")} for a in qs]


def _pending_starts(now):
    qs = Asset.objects.filter(archived=False, status=Asset.Status.READY, enabled=True, begin__gt=now).order_by("begin")[
        :10
    ]
    return [
        {"id": a.id, "name": a.name, "begin": timezone.localtime(a.begin).isoformat(timespec="minutes")} for a in qs
    ]


def dashboard_payload():
    now = timezone.now()
    rotators = _rotators()
    stopsets = _stopsets()
    assets = _asset_totals()
    return {
        "generated_at": timezone.localtime(now).isoformat(timespec="seconds"),
        "station": config.STATION_NAME,
        "version": settings.TOMATO_VERSION,
        "protocol": PROTOCOL_VERSION,
        "assets": assets,
        "rotators": rotators,
        "stopsets": stopsets,
        "activity": _activity(now),
        "expiring": _expiring(now),
        "upcoming": _pending_starts(now),
        "alerts": {
            "starved_rotators": [r["name"] for r in rotators if r["starved"]],
            "starved_stopsets": [s["name"] for s in stopsets if s["starved"]],
            "processing": assets["processing"],
            "no_eligible_assets": assets["eligible"] == 0,
        },
    }


@dashboard_access_required
def dashboard(request):
    return render(request, "dashboard/index.html", {"station": config.STATION_NAME})


@dashboard_access_required
def dashboard_data(request):
    payload = dashboard_payload()
    payload["can_delete"] = {
        "rotator": request.user.has_perm("tomato.delete_rotator"),
        "stopset": request.user.has_perm("tomato.delete_stopset"),
    }
    payload["user"] = request.user.username
    return JsonResponse(payload)


@dashboard_access_required
def dashboard_slots(request):
    try:
        local_date = datetime.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        local_date = timezone.localdate(timezone=schedule_timezone())
    payload = slots_payload(local_date)
    payload["djs"] = dj_rollup()
    synced = last_synced_at()
    payload["schedule_synced_at"] = timezone.localtime(synced).isoformat(timespec="minutes") if synced else None
    return JsonResponse(payload)


MODELS = {"rotator": Rotator, "stopset": Stopset}


@require_POST
@dashboard_access_required
def dashboard_action(request):
    kind = request.POST.get("kind")
    action = request.POST.get("action")
    model = MODELS.get(kind)

    if model is None or action not in ("enable", "disable", "delete"):
        return JsonResponse({"error": "Unknown action."}, status=400)

    perm = "delete" if action == "delete" else "change"
    if not request.user.has_perm(f"tomato.{perm}_{kind}"):
        return HttpResponseForbidden()

    try:
        obj = model.objects.get(id=request.POST.get("id"))
    except (model.DoesNotExist, ValueError, TypeError):
        return JsonResponse({"error": f"That {kind} no longer exists."}, status=404)

    name = obj.name
    if action == "delete":
        obj.delete()
        message = f"Deleted {kind} {name}."
    else:
        obj.enabled = action == "enable"
        obj.save()
        message = f"{'Resumed' if obj.enabled else 'Suspended'} {kind} {name}."

    return JsonResponse({"ok": True, "message": message})


@dashboard_access_required
def dashboard_manifest(request):
    station = config.STATION_NAME
    return JsonResponse(
        {
            "name": f"{station} Dashboard",
            "short_name": station[:12] or "Tomato",
            "description": "Tomato Radio Automation admin dashboard",
            "start_url": "/dashboard/",
            "scope": "/dashboard/",
            "display": "standalone",
            "orientation": "portrait",
            "background_color": "#18181b",
            "theme_color": "#18181b",
            "icons": [
                {"src": static("tomato/tomato.png"), "sizes": "1024x1024", "type": "image/png", "purpose": "any"},
                {"src": static("tomato/tomato.png"), "sizes": "1024x1024", "type": "image/png", "purpose": "maskable"},
            ],
        },
        content_type="application/manifest+json",
    )


SERVICE_WORKER = """\
// Network-first: the dashboard is only useful with fresh numbers, but keeping the
// shell cached means it still opens (showing the last data) with no signal.
const CACHE = "tomato-dashboard-v1"
const SHELL = "/dashboard/"

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.add(SHELL)).then(() => self.skipWaiting()))
})

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  )
})

self.addEventListener("fetch", (event) => {
  const { request } = event
  if (request.method !== "GET" || !request.url.includes("/dashboard/")) {
    return
  }
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok && request.mode === "navigate") {
          const copy = response.clone()
          caches.open(CACHE).then((cache) => cache.put(SHELL, copy))
        }
        return response
      })
      .catch(() => caches.match(request).then((hit) => hit || caches.match(SHELL)))
  )
})
"""


def dashboard_service_worker(request):
    # Served from /dashboard/ so its scope covers the app, and left unauthenticated
    # because a service worker request carries no session in some iOS cases
    return HttpResponse(SERVICE_WORKER, content_type="application/javascript")
