/**
 * streaming.js — minimal SSE client over fetch POST (HTTP POST /api/chat).
 * Emits parsed events to a handler: onEvent(eventName, dataObject).
 */

export class SSEClient {
  constructor(url = "/api/chat") {
    this.url = url;
    this.controller = null;
    this.onEvent = () => {};
    this.onEnd = () => {};
    this.onError = () => {};
  }

  get active() {
    return this.controller !== null;
  }

  abort() {
    if (this.controller) {
      this.controller.abort();
    }
  }

  async send(payload) {
    this.abort();
    const controller = new AbortController();
    this.controller = controller;

    let response;
    try {
      const token = localStorage.getItem("nyvexa_token");
      response = await fetch(this.url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
          "X-Nyvexa-Request": "1",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
    } catch (err) {
      if (this.controller !== controller) return;
      this.controller = null;
      if (err.name === "AbortError") {
        this.onEnd({ aborted: true });
        return;
      }
      this.onError("Network error — is the server running?");
      this.onEnd({ aborted: false });
      return;
    }

    if (!response.ok) {
      let detail = `Request failed (${response.status})`;
      try {
        const data = await response.json();
        if (data?.error) detail = data.error;
        else if (typeof data?.detail === "string") detail = data.detail;
        else if (Array.isArray(data?.detail) && data.detail[0]) {
          const d = data.detail[0];
          const where = Array.isArray(d?.loc) ? d.loc.join(".") : "body";
          detail = `Request rejected: ${d?.msg || "validation error"} (${where})`;
        }
      } catch {
        /* keep default */
      }
      if (this.controller !== controller) return;
      this.controller = null;
      this.onError(detail);
      this.onEnd({ aborted: false });
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let sawDone = false;

    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (this.controller !== controller) return;
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let separator;
        while ((separator = /\r?\n\r?\n/.exec(buffer))) {
          const frame = buffer.slice(0, separator.index);
          buffer = buffer.slice(separator.index + separator[0].length);
          const parsed = this.#parseFrame(frame);
          if (!parsed) continue;
          const { event, data } = parsed;
          if (event === "done" && !data.slot) sawDone = true;
          if (event === "error" && !data.slot) {
            this.onError(data.message || "Unknown error");
            continue;
          }
          this.onEvent(event, data);
        }
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        this.onError("Stream interrupted unexpectedly.");
      }
    } finally {
      if (this.controller === controller) {
        this.controller = null;
        this.onEnd({ aborted: controller.signal.aborted, completed: sawDone });
      }
    }
  }

  #parseFrame(frame) {
    let event = "message";
    const dataLines = [];
    for (const line of frame.split(/\r?\n/)) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (dataLines.length === 0) return null;
    let data = {};
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch {
      data = { text: dataLines.join("\n") };
    }
    return { event, data };
  }
}
