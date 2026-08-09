<script>
  import { singlePlayRotators } from "../stores/single-play-rotators"

  import SyncModal from "./modals/Sync.svelte"
  import SettingsModal from "./modals/Settings.svelte"
  import Player from "./Player.svelte"
  import Header from "./Header.svelte"
  import Alerts from "./Alerts.svelte"
  import Clock from "./Clock.svelte"
  import OnAir from "./OnAir.svelte"

  let showSettingsModal = false
  let showSyncModal = false
  let overdue

  $: isWide = $singlePlayRotators.enabled
</script>

<SyncModal bind:show={showSyncModal} isFromLogin={false} />
<SettingsModal bind:show={showSettingsModal} bind:showSyncModal />

<Alerts />

<div class="max-w-screen flex h-screen max-h-screen w-screen flex-col" class:tomato-flash-bg={overdue}>
  <Header bind:showSyncModal bind:showSettingsModal />
  <OnAir />
  <Clock {isWide} />
  <div
    class="mx-auto grid w-full flex-1 grid-cols-[2fr_1fr] grid-rows-[max-content_auto] gap-x-5 bg-base-100 px-2 pt-2"
    class:max-w-4xl={!isWide}
    class:max-w-7xl={isWide}
  >
    <Player bind:overdue />
  </div>
</div>
