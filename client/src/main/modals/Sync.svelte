<script>
  import Icon from "../../components/Icon.svelte"
  import Modal from "../../components/Modal.svelte"

  import { db, syncProgress } from "../../stores/db"
  import { conn, logout, hasInternet } from "../../stores/connection"
  import { prettyDatetime } from "../../utils"

  import autorenew from "@iconify/icons-mdi/autorenew"
  import lanConnect from "@iconify/icons-mdi/lan-connect"
  import lanDisconnect from "@iconify/icons-mdi/lan-disconnect"

  export let show = true
  export let isFromLogin = true
  export let title = `Connection status`
</script>

<Modal bind:show canDismiss={!isFromLogin}>
  <svelte:fragment slot="icon">
    {#if !$conn.connected}
      <Icon icon={lanDisconnect} class="h-8 w-8 md:h-12 md:w-12" />
    {:else if $syncProgress.syncing}
      <Icon icon={autorenew} class="h-8 w-8 animate-[spin_2s_linear_infinite] md:h-12 md:w-12" />
    {:else}
      <Icon icon={lanConnect} class="h-8 w-8 md:h-12 md:w-12" />
    {/if}
  </svelte:fragment>
  <svelte:fragment slot="title">{title}</svelte:fragment>
  <svelte:fragment slot="content">
    {#if $syncProgress.syncing}
      <span>
        {isFromLogin ? "Downloading" : "Synchronizing"} file <span class="font-mono">{$syncProgress.current}</span>
        of <span class="font-mono">{$syncProgress.total}</span>
      </span>
      <progress class="progress progress-primary w-full" value={$syncProgress.percent} max="100"></progress>
      <span class="max-w-md truncate font-mono text-sm italic">{$syncProgress.item}</span>
    {:else if $conn.connected}
      {#if $conn.ready}
        <h2 class="text-xl italic text-success">
          You are <strong>connected</strong> and up-to-date with the server!
        </h2>
      {:else}
        <h2 class="text-xl italic">Connecting...</h2>
      {/if}
    {:else}
      <h2 class="text-xl italic text-error">
        You are currently disconnected from the server. Tomato is attempting to reconnect.
      </h2>
    {/if}

    {#if $conn.didFirstSync}
      <div>
        <ul class="w-full list-disc text-left">
          <li>
            <div class="break-words">
              Server: <span class="select-text font-mono">
                {$conn.username} <span class="select-text font-bold text-info">@</span>
                {$conn.prettyHost}
              </span>
            </div>
          </li>
          <li>
            Internet connection is currently
            <span class="font-bold {$hasInternet ? 'text-success' : 'text-error'}">
              {$hasInternet ? "on" : "off"}line</span
            >.
          </li>
          <li>
            {#if $db.lastSync}
              Last update processed: <strong>{prettyDatetime($db.lastSync)}</strong>
            {:else}
              <em>
                Tomato <strong class="text-error underline">has not sync'd with the server</strong> since start up!
              </em>
            {/if}
          </li>
          <li>
            Local DB contains
            <strong>{$db.assets.length} asset{$db.assets.length !== 1 ? "s" : ""}</strong>,
            <strong>{$db.rotators.size} rotator{$db.rotators.size !== 1 ? "s" : ""}</strong>, and
            <strong>{$db.stopsets.length} stop set{$db.stopsets.length !== 1 ? "s" : ""}</strong>.
          </li>
        </ul>
      </div>
    {/if}
  </svelte:fragment>
  <svelte:fragment slot="extra-buttons">
    {#if isFromLogin}
      <button type="button" class="btn btn-error" on:click|preventDefault={() => logout()} tabindex="-1">
        Cancel &amp; Logout
      </button>
    {/if}
  </svelte:fragment>
</Modal>
