import { readonly, writable } from "svelte/store"

import { registerMessageHandler } from "./connection"

// Broadcast by the server every ~30s alongside its heartbeat: who's scheduled on the
// air right now, who's next, and this two-hour slot's stop set numbers. Stays null
// until the first broadcast (or when the server has no DJ schedule loaded).
const onAirData = writable(null)
export const onAir = readonly(onAirData)

registerMessageHandler("onair", (data) => onAirData.set(data || null))
