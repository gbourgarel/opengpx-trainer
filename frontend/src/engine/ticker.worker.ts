// The engine's clock. Browsers slow down the timers of a hidden page (down to one a minute),
// not those of a worker: the ride keeps its 4 ticks a second behind another tab.
setInterval(() => postMessage(0), 250)
export {}
