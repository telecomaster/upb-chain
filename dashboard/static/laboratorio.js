"use strict";

(() => {
    const hitos = [
        { ms: 0, vista: 0, primario: 0, firmas: 0, detalle: "Réplica 1 es el primario. Las cuatro réplicas están en línea." },
        { ms: 1200, vista: 0, primario: -1, firmas: 0, detalle: "La réplica 1 se desconecta. Las otras réplicas esperan el vencimiento del temporizador." },
        { ms: 3000, vista: 1, primario: 1, firmas: 0, detalle: "Las tres réplicas activas completan el cambio a la vista 1 y la réplica 2 queda como primario." },
        { ms: 3600, vista: 1, primario: 1, firmas: 0, detalle: "La réplica 2 propone un bloque en la nueva vista. Las réplicas activas intercambian sus votos." },
        { ms: 4200, vista: 1, primario: 1, firmas: 3, detalle: "Tres firmas de COMMIT forman el certificado. La nueva vista confirma el bloque." },
    ];
    const rotulos = { primary: "Primario", online: "En línea", offline: "Desconectada" };
    const replicas = Array.from(document.querySelectorAll(".lab-replica"));
    const botones = Array.from(document.querySelectorAll("[data-step]"));
    const posicion = document.getElementById("lab-position");
    const reproducir = document.getElementById("lab-play");
    const tiempo = document.getElementById("lab-time");
    const vista = document.getElementById("lab-view");
    const contador = document.getElementById("lab-signatures");
    const bloque = document.getElementById("lab-block-state");
    const descripcion = document.getElementById("lab-event");
    const formato = new Intl.NumberFormat("es-BO", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const ultimo = hitos.length - 1;
    let indice = 0;
    let temporizador = null;

    function mostrar(paso) {
        indice = paso;
        const { ms, vista: numero, primario, firmas, detalle } = hitos[indice];
        const segundos = formato.format(ms / 1000);
        const confirmado = firmas === 3;

        posicion.value = String(indice);
        posicion.setAttribute("aria-valuetext", segundos + " segundos, " + botones[indice].lastElementChild.textContent);
        tiempo.textContent = segundos + " s";
        vista.textContent = "Vista " + numero;
        contador.textContent = firmas + " de 3";
        bloque.dataset.confirmed = String(confirmado);
        bloque.textContent = confirmado ? "Bloque confirmado" : "Bloque pendiente";
        descripcion.textContent = detalle;
        botones.forEach((boton, i) => {
            if (i === indice) boton.setAttribute("aria-current", "step");
            else boton.removeAttribute("aria-current");
        });
        replicas.forEach((replica, i) => {
            const estado = i === primario ? "primary" : i === 0 && indice > 0 ? "offline" : "online";
            replica.dataset.replicaState = estado;
            replica.lastElementChild.textContent = rotulos[estado];
        });
    }

    function pausar() {
        window.clearTimeout(temporizador);
        temporizador = null;
        reproducir.textContent = indice === ultimo ? "Volver a reproducir" : "Reproducir";
    }

    function avanzar() {
        const demora = hitos[indice + 1].ms - hitos[indice].ms;
        temporizador = window.setTimeout(() => {
            mostrar(indice + 1);
            if (indice === ultimo) pausar();
            else avanzar();
        }, demora);
    }

    function seleccionar(paso) {
        mostrar(paso);
        pausar();
    }

    reproducir.addEventListener("click", () => {
        if (temporizador !== null) {
            pausar();
            return;
        }
        if (indice === ultimo) mostrar(0);
        reproducir.textContent = "Pausar";
        avanzar();
    });
    posicion.addEventListener("input", () => seleccionar(posicion.valueAsNumber));
    botones.forEach((boton) => {
        boton.addEventListener("click", () => seleccionar(Number(boton.dataset.step)));
        boton.disabled = false;
    });
    posicion.disabled = false;
    reproducir.disabled = false;
    mostrar(0);
})();
