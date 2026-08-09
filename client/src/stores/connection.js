import { ipcRenderer } from "electron"
import ReconnectingWebSocket from "reconnecting-websocket"
import { persisted } from "svelte-local-storage-store"
import { derived, get, readonly, writable } from "svelte/store"
import { protocol_version } from "../../../server/constants.json"
import { alert } from "./alerts"
import { acknowledgeLog, log, sendPendingLogs } from "./client-logs"
import { resetUserConfig, setServerConfig } from "./config"
import { clearAssetsDB, clearAssetState, syncAssetsDB } from "./db"

const connPersisted = persisted("conn", {
  username: "",
  password: "",
  host: "",
  authenticated: false, // Got at least one successful auth since login. Stays true on disconnect
  didFirstSync: false // Completed one whole sync
})
const connEphemeral = writable({
  connecting: false, // Before successful auth
  connected: false // Whether socket is "online" state or not (after successful auth)
})
const reloading = writable(false) // Whether the whole app is in the reloading process
let loggingOut = false
export const protocolVersion = protocol_version

// Nag (once per connect) when the server advertises a newer release than this client.
// Only real releases compare: preview/dev builds ("preview", "1.2.3-next.4-<sha>") and
// dev servers ("dev"/"unknown") never nag. Protocol mismatches already hard-fail login.
const isReleaseVersion = (v) => /^\d+\.\d+\.\d+$/.test(v)
const isOlderVersion = (a, b) => {
  const [av, bv] = [a, b].map((v) => v.split(".").map(Number))
  for (let i = 0; i < 3; i++) {
    if (av[i] !== bv[i]) {
      return av[i] < bv[i]
    }
  }
  return false
}
const checkForClientUpdate = (serverVersion, host) => {
  if (
    isReleaseVersion(TOMATO_VERSION) &&
    isReleaseVersion(serverVersion) &&
    isOlderVersion(TOMATO_VERSION, serverVersion)
  ) {
    const url = new URL(host)
    url.protocol = url.protocol === "wss:" ? "https:" : "http:"
    url.pathname = url.pathname.replace(/api$/, "desktop_downloads/")
    alert(
      `A newer Tomato client (v${serverVersion}) is available &mdash; you're running v${TOMATO_VERSION}. ` +
        `Download it from <a href="${url}" target="_blank" class="link font-bold">${url.host}</a>.`,
      "warning",
      null,
      true
    )
  }
}

const online = writable(navigator.onLine)
window.addEventListener("offline", () => online.set(false))
window.addEventListener("online", () => online.set(true))
export const hasInternet = readonly(online)

export const conn = derived(
  [connPersisted, connEphemeral, reloading],
  ([$connPersisted, $connEphemeral, $reloading]) => {
    let prettyHost = "unknown"
    try {
      prettyHost = new URL($connPersisted.host).host
    } catch {
      /* empty */
    }
    return {
      ...$connPersisted,
      ...$connEphemeral,
      ready: $connPersisted.authenticated && $connPersisted.didFirstSync, // App ready to run, whether online or not
      reloading: $reloading,
      prettyHost
    }
  }
)

const updateConn = ({ connecting, connected, ...restPersisted }) => {
  const restEphemeral = {}
  if (connected !== undefined) {
    restEphemeral.connected = connected
  }
  if (connecting !== undefined) {
    restEphemeral.connecting = connecting
  }
  if (Object.keys(restEphemeral).length > 0) {
    connEphemeral.update(($connEphemeral) => ({ ...$connEphemeral, ...restEphemeral }))
  }
  if (Object.keys(restPersisted).length > 0) {
    connPersisted.update(($connPersisted) => ({ ...$connPersisted, ...restPersisted }))
  }
}

let ws = (window._websocket = null)

// Heartbeat watchdog: the server sends a "ping" message every 30s. If we've seen one on this
// connection but then hear nothing at all for 95s, the socket is silently dead (e.g. network
// path dropped without a TCP reset) -- force a reconnect. Gated on serverSendsPings so a client
// talking to an older server without heartbeats never reconnect-loops.
let lastServerMessage = 0
let serverSendsPings = false
const HEARTBEAT_WATCHDOG_TIMEOUT = 95 * 1000
setInterval(() => {
  if (
    serverSendsPings &&
    ws &&
    ws.readyState === ReconnectingWebSocket.OPEN &&
    Date.now() - lastServerMessage > HEARTBEAT_WATCHDOG_TIMEOUT
  ) {
    console.warn("No server messages in over 95s. Connection appears dead, forcing reconnect.")
    ws.reconnect()
  }
}, 15000)

export const logout = (error = null, hardLogout = false) => {
  if (loggingOut) return
  loggingOut = true

  const wasInReadyState = get(conn).ready // hard refresh if app was in "ready" state

  // Send off pending logs before logout
  console.log(wasInReadyState)
  if (wasInReadyState) {
    log("logout")
    sendPendingLogs(true)
  }
  updateConn({ authenticated: false, connected: false, connecting: false, didFirstSync: false })
  clearAssetsDB()
  clearAssetState()
  setServerConfig({})
  resetUserConfig()

  const ipcChannel = hardLogout ? "clear-user-data-and-restart" : "refresh"

  if (wasInReadyState) {
    reloading.set(true)
    // Give some time for purge of pending logs to take effect
    setTimeout(() => ipcRenderer.invoke(ipcChannel, error), 2500)
  } else {
    ipcRenderer.invoke(ipcChannel, error)
  }
}

// Functions defined for various message types we get from server after authentication
const handleMessages = {
  data: async ({ config, ...data }) => {
    setServerConfig(config)
    const isFirstSync = !get(conn).didFirstSync
    await syncAssetsDB(data, isFirstSync)
    if (isFirstSync) {
      console.log("First sync completed!")
      updateConn({ didFirstSync: true })
    }
  },
  "ack-log": ({ success, id }) => {
    if (success) {
      console.log(`Acknowledged log ${id}`)
      acknowledgeLog(id)
    }
  },
  ping: () => {
    serverSendsPings = true
  },
  logout: () => {
    console.log("Got logout from server. Logging out.")
    logout({ type: "host", message: "The server forcibly logged you out." })
  },
  notify: ({ msg, level, timeout, connection_id }) => {
    alert(msg, level, timeout)
    messageServer("ack-action", { connection_id, msg: "Successfully notified user!" })
  }
}

export const registerMessageHandler = (name, handler) => {
  if (Object.hasOwn(handleMessages, name)) {
    console.warn(`Message handler ${name} already registered. Safely re-registering.`)
  }
  handleMessages[name] = handler
}

export const messageServer = (type, data) => {
  const { connected } = get(conn)
  if (ws && connected) {
    try {
      ws.send(JSON.stringify({ type, data }, null, ""))
      return true
    } catch (e) {
      console.error(`Error sending ${type} message to websocket`, e)
      return false
    }
  } else {
    console.error(`Tried to send a ${type} message when websocket wasn't created`)
    return false
  }
}

export const login = (username, password, host) => {
  return new Promise((resolve, reject) => {
    let gotAuthResponse = false
    let connTimeout
    let url

    if (ws && ws.readyState !== ReconnectingWebSocket.CLOSED) {
      console.error(
        `Rejecting call to login(). Called with websocket in readyState = ${ws.readyState}, expected closed (${ReconnectingWebSocket.CLOSED}`
      )
      reject({ type: "host", message: "A connection was in progress." })
      return
    }

    updateConn({ connecting: true })
    if (username !== undefined) {
      // Convert http[s]:// to ws[s]://
      if (["http", "https"].some((proto) => host.toLowerCase().startsWith(`${proto}://`))) {
        host = host.replace(/^http/i, "ws")
        // If not prefixed with ws[s]://, prefix it
      } else if (["ws", "wss"].every((proto) => !host.toLowerCase().startsWith(`${proto}://`))) {
        host = `wss://${host}`
      }

      try {
        url = new URL(host)
      } catch {
        updateConn({ connecting: false })
        reject({ type: "host", message: "Invalid server address. Please try another." })
        return
      }

      url.pathname = `${url.pathname}api`
      host = url.toString()
    } else {
      // Called with no args = logging back in on first load
      ;({ username, password, host } = get(conn)) // eslint-disable-line no-extra-semi
    }

    if (!username || !password) {
      updateConn({ connecting: false })
      reject({ type: "userpass", message: "You must specify a username and password." })
      return
    }

    ws = window._websocket = new ReconnectingWebSocket(host)
    ws.onerror = (e) => {
      console.error("Websocket error", e)
      const { ready, authenticated } = get(conn)
      // If we've never been authenticated before
      if (ready) {
        updateConn({ connected: false })
      } else if (authenticated) {
        logout({ type: "host", message: "A connection error occurred with the server. Please try again." })
      } else {
        logout({ type: "host", message: "Failed to shake hands with server. You're sure this address is correct?" })
      }
    }

    ws.onclose = () => {
      // A timer armed for this (now dead) connection must never fire into a later one
      clearTimeout(connTimeout)
      const { ready } = get(conn)
      if (ready) {
        // If we are in ready state, just update connection status, this is intermittent downtime
        updateConn({ connected: false })
      } else {
        // If we've not in ready state, reload application (clean login)
        logout({ type: "host", message: "A connection error occurred with the server. Please try again." })
      }
    }

    ws.onmessage = async (e) => {
      lastServerMessage = Date.now()
      try {
        const message = JSON.parse(e.data)
        if (!gotAuthResponse) {
          gotAuthResponse = true
          if (message.success) {
            updateConn({ authenticated: true, connecting: false, connected: true, username, password, host })
            clearTimeout(connTimeout)
            log("login")
            checkForClientUpdate(message.version, host)
            console.log("Successfully authenticated!")
            resolve()
          } else {
            console.log("Got false auth response. Logging out.")
            logout({ type: message.field || "host", message: message.error })
          }
        } else if (get(conn).authenticated) {
          const func = handleMessages[message.type]
          if (func) {
            await func(message.data)
          } else {
            console.log(`Unrecognized message type: ${message.type}`)
          }
        }
      } catch (error) {
        console.error("Error handling server message", error)
      }
    }
    ws.onopen = () => {
      gotAuthResponse = false
      lastServerMessage = Date.now()
      serverSendsPings = false // Re-detected per connection, in case the server changed
      updateConn({ connected: false, connecting: true })
      ws.send(JSON.stringify({ username, password, protocol_version, tomato: "radio-automation" }))
      // NOTE: ws.reconnect(), NOT ws.close() -- close() permanently disables
      // ReconnectingWebSocket's retries, which stranded clients offline until app restart
      clearTimeout(connTimeout)
      connTimeout = setTimeout(() => {
        console.warn("No auth response within 15s, forcing reconnect")
        ws.reconnect()
      }, 15000)
    }
  })
}
