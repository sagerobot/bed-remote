// ==UserScript==
// @name         Bed Remote helper
// @namespace    bed-remote.local
// @version      1.6
// @description  Tells Bed Remote (on this PC) what YouTube is playing and suggesting, so your phone can pick videos, run the up-next countdown, and notice when you fall asleep. Talks only to 127.0.0.1.
// @match        https://www.youtube.com/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @run-at       document-idle
// @noframes
// @updateURL    http://127.0.0.1:__PORT__/bed-remote.user.js
// @downloadURL  http://127.0.0.1:__PORT__/bed-remote.user.js
// ==/UserScript==

(() => {
  "use strict";
  const ENDPOINT = "http://127.0.0.1:__PORT__/api/yt";
  const PAGES = { home: "/", shorts: "/shorts", subs: "/feed/subscriptions" };
  const COUNTDOWN = 10;  // seconds, like YouTube's up-next
  const ID = /^[\w-]{11}$/;

  // Real clicks, keys and scrolls in the page (including the remote's own key presses).
  let lastGesture = 0;
  for (const ev of ["pointerdown", "keydown", "wheel"]) {
    window.addEventListener(ev, (e) => { if (e.isTrusted) lastGesture = Date.now(); }, true);
  }

  // ---- Shorts: count loops, auto-scroll, and fade out the last one ----
  let loops = 0, loopId = null, lastT = 0, loopLen = 0;
  let autoSwipe = false;     // Bed Remote says: go to the next Short when this one ends
  let finalMode = false;     // Bed Remote says: this is the last one; play it twice while fading out
  let fadeFrom = null, fadeVideo = null;

  function swipeNext() {
    const b = document.querySelector("#navigation-button-down button");
    if (b && b.offsetParent !== null) {
      // YouTube ignores a bare click(); a full press-and-release works.
      for (const t of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
        const Ev = t.startsWith("pointer") ? PointerEvent : MouseEvent;
        b.dispatchEvent(new Ev(t, { bubbles: true, cancelable: true, composed: true }));
      }
    } else {
      const c = document.querySelector("#shorts-container");
      if (c) c.scrollBy({ top: c.clientHeight });
    }
  }

  // ---- Auto-scroll guard: a Short that stops by itself gets started again ----
  // (YouTube's "Video paused. Continue watching?" box, a hiccup, or a Short that doesn't loop.)
  let untouched = 0;          // from Bed Remote: seconds since anyone touched anything (0 = guard off)
  let stoppedSince = 0, stoppedId = null, resumed = false;

  function guardShort() {
    const { id, short } = currentVideo();
    const v = short && Array.from(document.querySelectorAll("video"))
      .find((x) => x.offsetParent !== null && x.readyState > 0);
    if (!v || !(v.paused || v.ended) || untouched === 0) { stoppedSince = 0; return; }
    const now = Date.now();
    if (!stoppedSince || stoppedId !== id) { stoppedSince = now; stoppedId = id; return; }
    const stoppedFor = (now - stoppedSince) / 1000;
    // Only if nobody touched anything since before it stopped (so a pause you made stays paused).
    if (stoppedFor < 3 || untouched < stoppedFor + 2 || lastGesture > stoppedSince - 2000) return;
    const box = Array.from(document.querySelectorAll("ytd-popup-container yt-confirm-dialog-renderer"))
      .find(visible);
    const ok = box && box.querySelector("#confirm-button button, #confirm-button");
    if (ok) ok.click();
    if (v.ended && autoSwipe && !finalMode) swipeNext();
    else v.play().catch(() => {});
    stoppedSince = 0;
    resumed = true;
  }

  function restoreVolume() {
    if (fadeVideo && fadeFrom !== null) fadeVideo.volume = fadeFrom;
    fadeFrom = null; fadeVideo = null;
  }

  document.addEventListener("timeupdate", (e) => {
    const v = e.target;
    if (!(v instanceof HTMLVideoElement) || v.paused) return;
    const { id, short } = currentVideo();
    if (!short) return;
    if (id !== loopId) { loopId = id; loops = 0; lastT = v.currentTime; return; }
    if (v.currentTime + 1 < lastT && lastT > v.duration * 0.6) {
      loops++;
      if (autoSwipe && !finalMode) swipeNext();
    }
    lastT = v.currentTime;
    if (isFinite(v.duration) && v.duration > 0) {
      loopLen = Math.round(v.duration);
      if (finalMode) {
        // Volume slides from where it was down to nothing over the two plays.
        if (fadeFrom === null) { fadeFrom = v.volume; fadeVideo = v; }
        const progress = Math.min(1, (loops + v.currentTime / v.duration) / 2);
        v.volume = Math.max(0, fadeFrom * (1 - progress));
      }
    }
  }, true);  // capture: media events don't bubble

  const visible = (el) => !!el && el.offsetParent !== null && getComputedStyle(el).visibility !== "hidden";
  const text = (el) => (el ? el.textContent.replace(/\s+/g, " ").trim() : "");

  function currentVideo() {
    const s = location.pathname.match(/^\/shorts\/([\w-]+)/);
    if (s) return { id: "s:" + s[1], short: true };
    const v = new URLSearchParams(location.search).get("v");
    if (location.pathname === "/watch" && v) return { id: "v:" + v, short: false };
    return { id: null, short: false };
  }

  function playingVideo() {
    return Array.from(document.querySelectorAll("video"))
      .find((v) => !v.paused && !v.ended && v.readyState > 2) || null;
  }

  function idFrom(href) {
    try { const id = new URL(href, location.origin).searchParams.get("v"); return ID.test(id || "") ? id : null; }
    catch (e) { return null; }
  }

  // ---- Suggestions: every video tile showing on the current page ----
  // (the column next to a video, Home, Subscriptions, search results...)
  function scrapeVideos() {
    const current = new URLSearchParams(location.search).get("v");
    const seen = new Set(), out = [];
    const tiles = document.querySelectorAll(
      "yt-lockup-view-model, ytd-rich-item-renderer, ytd-video-renderer, ytd-compact-video-renderer, ytd-grid-video-renderer");
    for (const item of tiles) {
      if (item.offsetParent === null) continue;   // on a hidden page (YouTube keeps old pages around)
      const a = item.querySelector('a[href*="/watch?v="]');
      const id = a && idFrom(a.getAttribute("href"));
      if (!id || id === current || seen.has(id)) continue;
      const title = text(item.querySelector(".ytLockupMetadataViewModelTitle, #video-title, h3"))
        || a.getAttribute("title") || "";
      if (!title) continue;
      seen.add(id);
      const row = item.querySelector(".ytContentMetadataViewModelMetadataRow, #channel-name #text, ytd-channel-name #text");
      // innerText keeps the spaces between parts ("A and B" for collaborations).
      const channel = (row ? (row.innerText || row.textContent) : "").replace(/\s+/g, " ").trim()
        .split(/\s+[•·]\s+/)[0];
      const duration = (text(item.querySelector(".ytBadgeShapeText, badge-shape, ytd-thumbnail-overlay-time-status-renderer"))
        .match(/\d{1,2}:\d{2}(:\d{2})?/) || [""])[0];
      out.push({ id, title: title.slice(0, 150), channel: channel.slice(0, 60), duration });
      if (out.length >= 30) break;
    }
    return out;
  }

  // ---- Our own up-next countdown, so the phone can pause it while you browse ----
  let upnext = null;        // { id, title, channel, duration, deadline, paused, link }
  let handledEnd = null;    // the video whose ending we've already dealt with
  let hold = false;         // phone is scrolled down the list
  let cancelTries = 0;

  function goTo(id, link) {
    upnext = null;
    // Clicking YouTube's own link keeps the page (and fullscreen) instead of reloading.
    const a = link || document.querySelector(`a[href*="/watch?v=${id}"]`);
    if (a && document.contains(a)) a.click();
    else location.assign("https://www.youtube.com/watch?v=" + id);
  }

  function watchForEnd() {
    const { id } = currentVideo();
    const player = document.querySelector("#movie_player");
    const video = player && player.querySelector("video");
    if (upnext && id !== upnext.from) { upnext = null; return; }   // something else started
    if (!video || !video.ended) cancelTries = 0;
    if (!id || !video || !video.ended || handledEnd === id || upnext) return;
    // YouTube shows its own countdown only when its autoplay switch is on.
    const cancel = player.querySelector(".ytp-autonav-endscreen-upnext-cancel-button");
    if (!visible(cancel)) {
      if (++cancelTries > 6) handledEnd = id;  // autoplay is off (or YouTube changed); leave it alone
      return;
    }
    const link = player.querySelector("a.ytp-autonav-endscreen-link-container");
    const next = idFrom(link?.getAttribute("href") || "") || scrapeVideos()[0]?.id;
    if (!next) return;
    const fromList = scrapeVideos().find((v) => v.id === next) || {};
    cancel.click();           // stop YouTube's countdown; ours takes over
    handledEnd = id;
    cancelTries = 0;
    upnext = {
      from: id, id: next, link,
      title: text(player.querySelector(".ytp-autonav-endscreen-upnext-title")) || fromList.title || "Next video",
      channel: text(player.querySelector(".ytp-autonav-endscreen-upnext-author")) || fromList.channel || "",
      duration: fromList.duration || "",
      deadline: Date.now() + COUNTDOWN * 1000, paused: false,
    };
  }

  function stepCountdown() {
    if (!upnext) return;
    if (hold) { upnext.paused = true; return; }
    if (upnext.paused) { upnext.paused = false; upnext.deadline = Date.now() + COUNTDOWN * 1000; }  // start again
    if (Date.now() >= upnext.deadline) goTo(upnext.id, upnext.link);
  }

  function fadeAndPause() {
    const v = playingVideo();
    if (!v) return;
    const start = v.volume, steps = 40;
    let i = 0;
    const t = setInterval(() => {
      i++;
      v.volume = Math.max(0, start * (1 - i / steps));
      if (i >= steps) { clearInterval(t); v.pause(); v.volume = start; }
    }, 500);
  }

  function run(cmd) {
    if (cmd.do === "sleep") { upnext = null; fadeAndPause(); }
    else if (cmd.do === "stop") {   // end of the Shorts wind-down
      const v = playingVideo();
      if (v) v.pause();
      restoreVolume();              // back to normal for next time
      finalMode = false;
    }
    else if (cmd.do === "nav" && PAGES[cmd.to]) location.assign("https://www.youtube.com" + PAGES[cmd.to]);
    else if (cmd.do === "play" && ID.test(cmd.id)) goTo(cmd.id);
    else if (cmd.do === "upnext_cancel") upnext = null;
    else if (cmd.do === "upnext_play" && upnext) goTo(upnext.id, upnext.link);
  }

  // ---- Heartbeat to Bed Remote, once a second ----
  let lastId = null, busy = false, lastVideos = "", lastVideosSent = 0;
  function beat() {
    watchForEnd();
    stepCountdown();
    guardShort();
    if (busy) return;
    const { id, short } = currentVideo();
    const body = { playing: !!(id && playingVideo()), short };
    if (resumed) { body.resumed = true; resumed = false; }
    if (short) {
      body.short_id = id;
      body.loops = id === loopId ? loops : 0;
      body.loop_len = id === loopId ? loopLen : 0;
    }
    if (id && id !== lastId) {
      // The first video after a page load isn't reported: YouTube's autoplay never
      // reloads the page, so only later changes can be autoplays.
      if (lastId !== null) {
        body.event = "video";
        body.gesture = Date.now() - lastGesture < 5000;
      }
      lastId = id;
    }
    const videos = scrapeVideos(), key = JSON.stringify(videos);
    if (key !== lastVideos || Date.now() - lastVideosSent > 10000) {
      body.videos = videos; lastVideos = key; lastVideosSent = Date.now();
    }
    body.upnext = upnext && {
      id: upnext.id, title: upnext.title, channel: upnext.channel, duration: upnext.duration,
      paused: upnext.paused, left: Math.max(0, Math.ceil((upnext.deadline - Date.now()) / 1000)),
    };
    busy = true;
    GM_xmlhttpRequest({
      method: "POST",
      url: ENDPOINT,
      headers: { "Content-Type": "application/json", "X-Bed-Remote-Helper": "1" },
      data: JSON.stringify(body),
      timeout: 3000,
      onload: (r) => {
        busy = false;
        try {
          const reply = JSON.parse(r.responseText);
          hold = reply.hold === true;
          autoSwipe = reply.swipe === true;
          const wasFinal = finalMode;
          finalMode = reply.final === true;
          untouched = Number.isFinite(reply.untouched) ? reply.untouched : 0;
          if (wasFinal && !finalMode) restoreVolume();  // you touched something: undo the fade
          (reply.cmds || []).forEach(run);
        } catch (e) { /* Bed Remote not running */ }
      },
      onerror: () => { busy = false; hold = false; untouched = 0; },
      ontimeout: () => { busy = false; hold = false; untouched = 0; },
    });
  }
  setInterval(beat, 1000);
})();
