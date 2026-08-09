<script>
  import { onAir } from "../stores/onair"

  const clock = (iso) => (iso || "").slice(11, 16)
  // All timestamps arrive rendered in BRC local time; display them verbatim. Include
  // the date when it isn't the current BRC day (e.g. "next up" before the event starts),
  // judged against the server's current slot rather than this machine's clock.
  const when = (iso, today) => {
    if (!iso) return ""
    return iso.slice(0, 10) === today ? clock(iso) : `${iso.slice(5, 10)} ${clock(iso)}`
  }

  $: slot = $onAir?.slot
  $: expected = slot?.expected_stopsets
  $: behind = slot && expected !== null && slot.played_stopsets < expected && slot.overdue > 0
</script>

{#if $onAir && ($onAir.on_air || $onAir.next_up)}
  <div class="flex items-center justify-center gap-4 bg-base-200 px-5 py-1 text-sm md:text-base">
    {#if $onAir.on_air}
      <span class="flex items-center gap-2">
        <span class="inline-block h-2.5 w-2.5 animate-pulse rounded-full bg-error"></span>
        <span class="font-bold">ON AIR: {$onAir.on_air.dj}</span>
        <span class="opacity-60">until {clock($onAir.on_air.until)}</span>
      </span>
    {/if}
    {#if $onAir.next_up}
      <span class="opacity-75">
        Next: <span class="font-semibold">{$onAir.next_up.dj}</span> at {when($onAir.next_up.at, slot?.start.slice(0, 10))}
      </span>
    {/if}
    {#if slot}
      <span class="font-mono" class:text-error={behind} class:text-success={!behind}>
        ad rolls {clock(slot.start)}&ndash;{clock(slot.end)}:
        {slot.played_stopsets}{expected !== null ? ` of ${expected}` : ""} played{slot.skipped_stopsets
          ? `, ${slot.skipped_stopsets} skipped`
          : ""}{slot.overdue ? `, ${slot.overdue} overdue` : ""}
      </span>
    {/if}
  </div>
{/if}
