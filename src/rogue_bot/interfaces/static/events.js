// Only the read channel reconnects. Commands always go through the POST handler.
export function watchState(update, refresh) {
  let source, watchdog, retryTimer, pollTimer, stopped = false;
  let delay = 2000, poll;

  function startPolling() {
    if (poll) return;
    const run = async () => {
      await refresh();
      if (!stopped && poll === run) pollTimer = setTimeout(run, 1800);
    };
    poll = run;
    run();
  }

  function fallback() {
    clearTimeout(watchdog);
    source?.close();
    source = null;
    if (stopped) return;
    startPolling();
    if (window.EventSource) {
      retryTimer = setTimeout(connect, delay);
      delay = Math.min(30000, delay * 2);
    }
  }

  function armTimeout() {
    clearTimeout(watchdog);
    watchdog = setTimeout(fallback, 25000);
  }

  function connect() {
    if (stopped) return;
    if (!window.EventSource) return fallback();
    try {
      source = new EventSource('/events');
    } catch {
      fallback();
      return;
    }
    const stream = source;
    let history;
    watchdog = setTimeout(fallback, 5000);
    stream.onerror = () => {
      if (source === stream) fallback();
    };
    stream.addEventListener('ping', () => {
      if (source === stream) armTimeout();
    });
    stream.onmessage = (event) => {
      if (source !== stream) return;
      let state;
      try {
        state = JSON.parse(event.data);
        history = state.history ?? history;
        if (!Array.isArray(history)) throw Error();
      } catch {
        fallback();
        return;
      }
      poll = null;
      clearTimeout(pollTimer);
      delay = 2000;
      armTimeout();
      update({ ...state, history });
    };
  }

  connect();
  return () => {
    stopped = true;
    clearTimeout(pollTimer);
    clearTimeout(retryTimer);
    fallback();
  };
}
