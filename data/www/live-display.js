// One small RGB request at a time. Background tabs stop polling the device.
globalThis.startLiveDisplay = function ({canvas, status, onMode}) {
    let timer, controller, inFlight = false, stopped = false;
    let etag = null;
    let fastRetryArmed = false, nextFastRetry = 0;
    function setStatus(message) {
        if (status.textContent !== message) (globalThis.I18n ? I18n.text(status, message) : status.textContent = message);
    }

    function render(rgb) {
        try {
            if (MatrixDisplay.draw(canvas, rgb) === false) throw new Error('Canvas unavailable');
            return true;
        } catch (error) {
            setStatus('This browser could not render the clock display.');
            canvas.setAttribute('aria-label', 'Display rendering unavailable');
            return false;
        }
    }

    render(new Uint8Array(768));

    async function refresh() {
        if (stopped || document.hidden || inFlight) return;
        clearTimeout(timer);
        inFlight = true;
        controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 3000);
        const started = performance.now(), wall = Date.now();
        let delay = 250, awaitingTransport = true;
        try {
            const response = await fetch('/api/display/frame', {cache: 'no-store', signal: controller.signal,
                headers: etag ? {'If-None-Match': etag} : {}});
            awaitingTransport = false;
            if (response.status === 204) {
                fastRetryArmed = false;
                if (!stopped && !document.hidden) setStatus('Waiting for a fresh display frame…');
                return;
            }
            if (response.status === 304 && etag) {
                if (stopped || document.hidden) return;
                canvas.setAttribute('aria-label', 'Live display from your clock');
                const mode = response.headers.get('X-Display-Mode');
                if (mode) onMode(mode);
                setStatus('Live from your clock');
                return;
            }
            if (!response.ok) throw new Error('Display unavailable');
            // Only a rejected 200 body read qualifies, not setup or pixel processing errors.
            const body = response.arrayBuffer();
            awaitingTransport = response.status === 200;
            const buffer = await body;
            awaitingTransport = false;
            const rgb = new Uint8Array(buffer);
            if (rgb.length !== 32 * 8 * 3) throw new Error('Invalid display frame');
            if (stopped || document.hidden) return;
            if (!render(rgb)) {
                fastRetryArmed = false;
                etag = null; // Retry the frame rather than accepting a 304 for an undrawn image.
                delay = 1500;
                return;
            }
            canvas.setAttribute('aria-label', 'Live display from your clock');
            etag = response.headers.get('ETag');
            canvas.dataset.frameSequence = response.headers.get('X-Display-Sequence') || '';
            const mode = response.headers.get('X-Display-Mode');
            if (mode) onMode(mode);
            setStatus('Live from your clock');
            fastRetryArmed = true;
        } catch (error) {
            delay = 1500;
            // Advance one poll after a quick transport loss. Only a new paint re-arms it.
            const now = performance.now();
            if (fastRetryArmed && awaitingTransport && error?.name === 'TypeError' &&
                !stopped && !document.hidden && !controller.signal.aborted &&
                now >= nextFastRetry && Math.max(now - started, Date.now() - wall) < 250) {
                delay = 50;
                nextFastRetry = now + 5000;
            }
            fastRetryArmed = false;
            if (!stopped && !document.hidden) {
                setStatus('Live display disconnected — reconnecting…');
                canvas.setAttribute('aria-label', 'Last display frame; connection lost');
            }
        } finally {
            clearTimeout(timeout);
            inFlight = false;
            if (!stopped && !document.hidden) timer = setTimeout(refresh, delay);
        }
    }

    function visibilityChanged() {
        clearTimeout(timer);
        if (document.hidden) {
            fastRetryArmed = false;
            if (controller) controller.abort();
        } else refresh();
    }

    document.addEventListener('visibilitychange', visibilityChanged);
    refresh();
    return {
        refresh,
        stop() {
            stopped = true;
            clearTimeout(timer);
            if (controller) controller.abort();
            document.removeEventListener('visibilitychange', visibilityChanged);
        }
    };
};
