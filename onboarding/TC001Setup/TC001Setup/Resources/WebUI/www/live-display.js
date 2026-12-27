// One small RGB request at a time. Background tabs stop polling the device.
globalThis.startLiveDisplay = function ({canvas, status, onMode, onReadingChange}) {
    let timer, controller, inFlight = false, stopped = false;
    let etag = null;
    let askRevision = !!onReadingChange, revision = null;
    // A revision is opaque and independent of both display mode and pixel ETag.
    // Only compare consecutive accepted frames. Older clocks need just one probe.
    function observeReading(response) {
        if (!askRevision || (response.status !== 200 && response.status !== 304)) return;
        if (response.status === 304 && response.headers.get('ETag') !== etag) return;
        const token = response.headers.get('X-R');
        if (token === null) askRevision = false;
        const previous = revision;
        revision = /^[0-9a-f]{8}$/.test(token) ? token : null;
        if (previous && revision && previous !== revision) onReadingChange();
    }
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
        const request = new AbortController();
        controller = request;
        const timeout = setTimeout(() => request.abort(), 3000);
        const started = performance.now(), wall = Date.now();
        function checkFrame() {
            if (request.signal.aborted || Math.max(performance.now()-started, Date.now()-wall) > 3000)
                throw new Error('Expired frame');
        }
        let delay = 250;
        try {
            const headers = etag ? {'If-None-Match': etag} : {};
            if (askRevision) headers['X-R'] = '1';
            const response = await fetch('/api/display/frame', {cache: 'no-store', signal: request.signal,
                mode: 'same-origin', redirect: 'error', headers});
            checkFrame();
            if (response.status === 204) {
                if (!stopped && !document.hidden) setStatus('Waiting for a fresh display frame…');
                return;
            }
            if (response.status === 304 && etag) {
                if (stopped || document.hidden) return;
                canvas.setAttribute('aria-label', 'Live display from your clock');
                const mode = response.headers.get('X-Display-Mode');
                if (mode) onMode(mode);
                observeReading(response);
                setStatus('Live from your clock');
                return;
            }
            if (!response.ok) throw new Error('Display unavailable');
            const rgb = new Uint8Array(await response.arrayBuffer());
            checkFrame();
            if (rgb.length !== 32 * 8 * 3) throw new Error('Invalid display frame');
            if (stopped || document.hidden) return;
            if (!render(rgb)) {
                etag = null; // Retry the frame rather than accepting a 304 for an undrawn image.
                delay = 1500;
                return;
            }
            canvas.setAttribute('aria-label', 'Live display from your clock');
            etag = response.headers.get('ETag');
            canvas.dataset.frameSequence = response.headers.get('X-Display-Sequence') || '';
            const mode = response.headers.get('X-Display-Mode');
            if (mode) onMode(mode);
            observeReading(response);
            setStatus('Live from your clock');
        } catch (error) {
            delay = 1500;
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
            revision = null;
            if (controller) controller.abort();
        } else refresh();
    }

    document.addEventListener('visibilitychange', visibilityChanged);
    refresh();
    return {
        refresh,
        get stopped() { return stopped; },
        // The navigation POST schedules its own status read. A pre-POST frame may still arrive.
        resetRevision() { revision = null; },
        stop() {
            stopped = true;
            clearTimeout(timer);
            if (controller) controller.abort();
            document.removeEventListener('visibilitychange', visibilityChanged);
        }
    };
};
