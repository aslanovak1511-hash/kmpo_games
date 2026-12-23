/* Страница маршрута: прогресс, мой код, сканер, клики ---------------------- */

(() => {
    "use strict";

    const DOD = window.DOD;
    if (!DOD) {
        return;
    }

    const data = window.DOD_ROUTE || { total: 5, stations: [] };
    const KEYS = DOD.KEYS;

    const emptyBlock = document.getElementById("route-empty");
    const contentBlock = document.getElementById("route-content");
    const progressCount = document.getElementById("progress-count");
    const progressTotal = document.getElementById("progress-total");
    const progressBar = document.getElementById("progress-bar");
    const progressWrap = document.getElementById("progress");
    const stationsBadge = document.getElementById("stations-badge");
    const allDoneBlock = document.getElementById("all-done");
    const stationCards = Array.from(document.querySelectorAll(".station-card"));

    const ticketModal = document.getElementById("ticket-modal");
    const ticketCodeValue = document.getElementById("ticket-code-value");
    const ticketQrImage = document.getElementById("ticket-qr-image");
    const ticketDownload = document.getElementById("ticket-download");
    const ticketCopy = document.getElementById("ticket-copy");

    const scannerModal = document.getElementById("scanner-modal");
    const scannerBox = document.getElementById("qr-reader");
    const scannerStatus = document.getElementById("scanner-status");

    let participantId = null;
    let ticketCode = null;
    let currentProgress = null;
    let scanner = null;
    let scannerStarting = false;
    let scannerBusy = false;

    const SEEN_KEY = "dod_goals_seen_stations";

    function getSeenStations() {
        try {
            const raw = sessionStorage.getItem(SEEN_KEY);
            return new Set(raw ? JSON.parse(raw) : []);
        } catch (_error) {
            return new Set();
        }
    }

    function saveSeenStations(set) {
        try {
            sessionStorage.setItem(SEEN_KEY, JSON.stringify(Array.from(set)));
        } catch (_error) {
            // ignore
        }
    }

    function showEmpty() {
        participantId = null;
        ticketCode = null;
        storageRemoveParticipant();
        if (emptyBlock) {
            emptyBlock.hidden = false;
        }
        if (contentBlock) {
            contentBlock.hidden = true;
        }
    }

    function showContent() {
        if (emptyBlock) {
            emptyBlock.hidden = true;
        }
        if (contentBlock) {
            contentBlock.hidden = false;
        }
    }

    function storageRemoveParticipant() {
        DOD.storageRemove(KEYS.participant);
        DOD.storageRemove(KEYS.ticket);
    }

    function renderProgress(progress) {
        currentProgress = progress;
        const total = progress.total || data.total || 5;
        const visited = new Set((progress.visited || []).map(Number));
        const count = visited.size;

        if (progressCount) {
            progressCount.textContent = String(count);
        }
        if (progressTotal) {
            progressTotal.textContent = String(total);
        }
        if (progressBar) {
            progressBar.style.width = Math.min(100, Math.round(count / total * 100)) + "%";
        }
        if (progressWrap) {
            progressWrap.setAttribute("aria-valuemax", String(total));
            progressWrap.setAttribute("aria-valuenow", String(count));
        }
        if (stationsBadge) {
            stationsBadge.textContent = count + " / " + total;
        }

        stationCards.forEach(card => {
            const stationId = Number(card.dataset.stationId);
            const done = visited.has(stationId);
            card.classList.toggle("is-done", done);
            const state = card.querySelector(".station-card__state");
            if (state) {
                state.textContent = done ? "Пройдена" : "Не пройдена";
            }
            if (done) {
                const num = card.querySelector(".station-card__num");
                if (num) {
                    num.textContent = "✓";
                }
            } else {
                const index = data.stations.findIndex(item => item.id === stationId);
                const num = card.querySelector(".station-card__num");
                if (num) {
                    num.textContent = String(index >= 0 ? index + 1 : stationId);
                }
            }
        });

        const allDone = count >= total;
        if (allDoneBlock) {
            allDoneBlock.hidden = !allDone;
        }

        // Цели Метрики: по одной на каждую впервые пройденную в этой сессии станцию.
        const seen = getSeenStations();
        let changed = false;
        visited.forEach(stationId => {
            if (stationId >= 1 && stationId <= 5 && !seen.has(stationId)) {
                seen.add(stationId);
                changed = true;
                DOD.reachGoal("station_" + stationId);
            }
        });
        if (changed) {
            saveSeenStations(seen);
        }
        if (allDone && !seen.has("all_done")) {
            seen.add("all_done");
            saveSeenStations(seen);
            DOD.reachGoal("all_stations_done");
        }
    }

    async function loadProgress(options) {
        const opts = options || {};
        if (!participantId) {
            showEmpty();
            return null;
        }
        try {
            const progress = await DOD.apiFetch("/api/participant/me", {
                participantId: participantId
            });
            ticketCode = progress.ticket_code;
            DOD.storageSet(KEYS.ticket, ticketCode);
            showContent();
            renderProgress(progress);
            return progress;
        } catch (error) {
            if (error.httpStatus === 401 || error.httpStatus === 404) {
                showEmpty();
                DOD.toast("Сессия участника не найдена. Начните маршрут заново.", "error");
                return null;
            }
            if (!opts.silent) {
                DOD.toast(error.message, "error");
            }
            return null;
        }
    }

    function ticketUrl() {
        return "/api/participant/ticket-qr.png?ticket_code=" + encodeURIComponent(ticketCode || "");
    }

    function openTicketModal() {
        if (!ticketCode) {
            return;
        }
        ticketCodeValue.textContent = ticketCode;
        ticketQrImage.src = ticketUrl();
        ticketQrImage.hidden = false;
        ticketDownload.href = ticketUrl();
        ticketDownload.download = "ticket-" + ticketCode + ".png";
        DOD.openModal(ticketModal);
    }

    async function copyTicket() {
        if (!ticketCode) {
            return;
        }
        try {
            await navigator.clipboard.writeText(ticketCode);
            DOD.toast("Код скопирован", "success");
        } catch (_error) {
            DOD.toast("Не удалось скопировать. Выделите код вручную.");
        }
    }

    /* Сканер --------------------------------------------------------------- */

    function extractStationCode(text) {
        const value = String(text || "").trim();
        if (!value) {
            return "";
        }
        try {
            const url = new URL(value, window.location.origin);
            const match = /\/s\/([A-Za-z0-9]+)/.exec(url.pathname);
            if (match) {
                return match[1].toUpperCase();
            }
        } catch (_error) {
            // это не URL
        }
        const match = /\/s\/([A-Za-z0-9]+)/.exec(value);
        if (match) {
            return match[1].toUpperCase();
        }
        return value.toUpperCase();
    }

    async function stopScanner() {
        if (!scanner) {
            return;
        }
        const instance = scanner;
        scanner = null;
        try {
            await instance.stop();
        } catch (_error) {
            // уже остановлен
        }
        try {
            await instance.clear();
        } catch (_error) {
            // ignore
        }
    }

    async function openScanner() {
        DOD.openModal(scannerModal);
        if (scannerStarting || scanner) {
            return;
        }
        if (typeof window.Html5Qrcode !== "function") {
            scannerStatus.textContent =
                "Сканер недоступен (библиотека не загрузилась). Введите код станции вручную или откройте ссылку из QR.";
            return;
        }
        scannerStarting = true;
        scannerStatus.textContent = "Запрашиваем доступ к камере…";
        try {
            const instance = new window.Html5Qrcode("qr-reader");
            await instance.start(
                { facingMode: "environment" },
                {
                    fps: 10,
                    qrbox: (viewfinderWidth, viewfinderHeight) => {
                        const minEdge = Math.min(viewfinderWidth, viewfinderHeight);
                        const size = Math.max(160, Math.floor(minEdge * 0.72));
                        return { width: size, height: size };
                    }
                },
                decodedText => {
                    handleScan(decodedText);
                },
                () => {
                    // кадр без QR — нормальная ситуация
                }
            );
            scanner = instance;
            scannerStatus.textContent = "Наведите камеру на QR станции.";
        } catch (error) {
            scannerStatus.textContent =
                "Не удалось открыть камеру. Разрешите доступ в настройках браузера или используйте ссылку из QR.";
            try {
                await instance.clear();
            } catch (_ignore) {
                // ignore
            }
        } finally {
            scannerStarting = false;
        }
    }

    async function handleScan(decodedText) {
        if (scannerBusy) {
            return;
        }
        const code = extractStationCode(decodedText);
        if (!code) {
            return;
        }
        scannerBusy = true;
        scannerStatus.textContent = "Проверяем код…";
        await stopScanner();
        await redeemCode(code);
        scannerBusy = false;
    }

    async function redeemCode(stationCode) {
        if (!participantId) {
            showEmpty();
            return;
        }
        try {
            const result = await DOD.apiFetch("/api/code/redeem", {
                method: "POST",
                participantId: participantId,
                json: { station_code: stationCode }
            });
            DOD.closeModal(scannerModal);
            DOD.toast("Станция «" + (result.station_name || result.station_id) + "» засчитана ✅", "success");
            await loadProgress({ silent: true });
        } catch (error) {
            if (error.code === "already_visited") {
                DOD.closeModal(scannerModal);
                DOD.toast("Станция уже засчитана ранее", "");
                await loadProgress({ silent: true });
                return;
            }
            if (error.httpStatus === 401 || error.httpStatus === 404) {
                DOD.closeModal(scannerModal);
                showEmpty();
                DOD.toast("Участник не найден. Начните маршрут заново.", "error");
                return;
            }
            scannerStatus.textContent = error.message;
            DOD.toast(error.message, "error");
        }
    }

    /* Клики по соцсетям ---------------------------------------------------- */

    async function trackClick(kind) {
        if (!participantId) {
            return;
        }
        try {
            const result = await DOD.apiFetch("/api/event", {
                method: "POST",
                participantId: participantId,
                json: { kind: kind }
            });
            if (result.visit_recorded) {
                DOD.toast(
                    "Станция «" + result.station_name + "» засчитана ✅",
                    "success"
                );
            }
            window.setTimeout(() => {
                loadProgress({ silent: true });
            }, 400);
        } catch (_error) {
            // клик по ссылке не должен блокироваться ошибкой API
        }
    }

    /* Привязка обработчиков ------------------------------------------------- */

    const showTicketButton = document.getElementById("show-ticket");
    if (showTicketButton) {
        showTicketButton.addEventListener("click", openTicketModal);
    }
    const showTicketDone = document.getElementById("show-ticket-done");
    if (showTicketDone) {
        showTicketDone.addEventListener("click", openTicketModal);
    }
    if (ticketCopy) {
        ticketCopy.addEventListener("click", copyTicket);
    }
    if (ticketQrImage) {
        ticketQrImage.addEventListener("error", () => {
            ticketQrImage.hidden = true;
        });
    }

    const scanButton = document.getElementById("scan-qr");
    if (scanButton) {
        scanButton.addEventListener("click", openScanner);
    }
    const stopButton = document.getElementById("stop-scanner");
    if (stopButton) {
        stopButton.addEventListener("click", async () => {
            await stopScanner();
            DOD.closeModal(scannerModal);
        });
    }

    const manualForm = document.getElementById("manual-code-form");
    if (manualForm) {
        manualForm.addEventListener("submit", async event => {
            event.preventDefault();
            const input = document.getElementById("manual-station-code");
            const error = document.getElementById("manual-code-error");
            const code = extractStationCode(input.value);
            if (!code) {
                error.textContent = "Введите код станции или вставьте ссылку из QR.";
                input.focus();
                return;
            }
            error.textContent = "";
            await stopScanner();
            await redeemCode(code);
        });
    }

    document.querySelectorAll("[data-event-kind]").forEach(link => {
        link.addEventListener("click", () => {
            const kind = link.dataset.eventKind;
            if (link.dataset.goal) {
                DOD.reachGoal(link.dataset.goal);
            }
            trackClick(kind);
        });
    });

    document.querySelectorAll('[data-goal="review_click"]').forEach(link => {
        link.addEventListener("click", () => DOD.reachGoal("review_click"));
    });

    const noParticipantButton = document.getElementById("scan-no-participant");
    if (noParticipantButton) {
        noParticipantButton.addEventListener("click", () => showEmpty());
    }

    /* Инициализация --------------------------------------------------------- */

    participantId = DOD.storageGet(KEYS.participant);
    ticketCode = DOD.storageGet(KEYS.ticket);

    if (participantId) {
        loadProgress({ silent: true });
    } else {
        showEmpty();
    }

    // Ежедневная перепроверка при возврате на вкладку.
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible" && participantId && !scanner) {
            loadProgress({ silent: true });
        }
    });
})();
