/* As peças novas da página. Tudo aqui é acréscimo: sem este arquivo os filtros
   têm botão, o desafio mostra as cinco perguntas e a lista fica como veio. */
(() => {
  "use strict";

  document.documentElement.classList.add("js");
  const parado = matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- foto que não veio ----------
     A Amazon responde 200 com um GIF de 1x1 quando não tem a foto. */
  function vigiar(img) {
    const conferir = () => { if (img.complete && img.naturalWidth < 2) img.remove(); };
    img.addEventListener("load", conferir);
    img.addEventListener("error", () => {
      // A versão grande do Mercado Livre não é garantida; a pequena é.
      const pequena = img.src.replace(/-F\.webp$/, "-P.webp");
      if (pequena !== img.src) img.src = pequena;
      else img.remove();
    });
    conferir();
  }
  document.querySelectorAll("[data-foto] img").forEach(vigiar);

  /* ---------- luz do cartão ---------- */
  document.addEventListener("pointermove", (e) => {
    const cartao = e.pointerType === "mouse" && e.target.closest("[data-brilho]");
    if (!cartao) return;
    const caixa = cartao.getBoundingClientRect();
    cartao.style.setProperty("--mx", `${e.clientX - caixa.left}px`);
    cartao.style.setProperty("--my", `${e.clientY - caixa.top}px`);
  }, { passive: true });

  /* ---------- curva e medidor entram quando aparecem ---------- */
  if (!parado && "IntersectionObserver" in window) {
    const olho = new IntersectionObserver((entradas) => {
      for (const { isIntersecting, target } of entradas) {
        if (!isIntersecting) continue;
        target.classList.remove("espera");
        target.classList.add("desenha");
        olho.unobserve(target);
      }
    }, { threshold: 0.35 });
    // A vitrine que rola fica de fora: lá a opacidade é do scroll.js.
    document.querySelectorAll("[data-medidor], [data-curva]").forEach((el) => {
      if (el.closest("[data-vitrine]")) return;
      el.classList.add("espera");
      olho.observe(el);
    });
  }

  /* ---------- o preço de cada dia debaixo do dedo ---------- */
  document.querySelectorAll("[data-curva]").forEach((curva) => {
    const svg = curva.querySelector("svg");
    const fio = curva.querySelector("[data-fio]");
    const dica = curva.querySelector("[data-dica]");
    const marcas = [...curva.querySelectorAll("[data-marcas] li")].map((li) => ({
      x: +li.dataset.x, y: +li.dataset.y, texto: `${li.dataset.dia}: ${li.textContent}`,
    }));
    if (!marcas.length) return;
    const { width: largura, height: altura } = svg.viewBox.baseVal;
    const mostrar = (e) => {
      const caixa = svg.getBoundingClientRect();
      const x = ((e.clientX - caixa.left) / caixa.width) * largura;
      const perto = marcas.reduce((a, b) => (Math.abs(b.x - x) < Math.abs(a.x - x) ? b : a));
      const pct = (perto.x / largura) * 100;
      fio.style.left = `${pct}%`;
      fio.style.setProperty("--y", `${(perto.y / altura) * 100}%`);
      dica.style.left = `${Math.max(16, Math.min(84, pct))}%`;
      dica.textContent = perto.texto;
      fio.hidden = dica.hidden = false;
    };
    svg.addEventListener("pointermove", mostrar);
    svg.addEventListener("pointerdown", mostrar);
    svg.addEventListener("pointerleave", () => { fio.hidden = dica.hidden = true; });
  });

  /* ---------- confete: cupom copiado e desafio ---------- */
  function festa(x, y, quantos) {
    if (parado) return;
    const tela = document.createElement("canvas");
    tela.className = "festa";
    const escala = Math.min(2, devicePixelRatio || 1);
    tela.width = innerWidth * escala;
    tela.height = innerHeight * escala;
    document.body.append(tela);
    const c = tela.getContext("2d");
    c.scale(escala, escala);
    const cores = ["#22c55e", "#4ade80", "#a78bfa", "#fbbf24", "#38bdf8"];
    const papeis = Array.from({ length: quantos }, (_, i) => {
      const rumo = Math.random() * Math.PI * 2;
      const forca = 160 + Math.random() * 420;
      return {
        x, y, vx: Math.cos(rumo) * forca, vy: Math.sin(rumo) * forca - 260,
        lado: 5 + Math.random() * 6, giro: Math.random() * 6, cor: cores[i % cores.length],
      };
    });
    let antes = performance.now();
    const fim = antes + 1700;
    requestAnimationFrame(function quadro(agora) {
      const dt = Math.min(0.033, (agora - antes) / 1000);
      antes = agora;
      c.clearRect(0, 0, innerWidth, innerHeight);
      c.globalAlpha = Math.max(0, Math.min(1, (fim - agora) / 500));
      for (const p of papeis) {
        p.vy += 900 * dt;
        p.vx *= 1 - 1.4 * dt;
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        p.giro += 7 * dt;
        c.save();
        c.translate(p.x, p.y);
        c.rotate(p.giro);
        c.fillStyle = p.cor;
        c.fillRect(-p.lado / 2, -p.lado / 2, p.lado, p.lado * Math.abs(Math.cos(p.giro)));
        c.restore();
      }
      if (agora < fim) requestAnimationFrame(quadro);
      else tela.remove();
    });
  }
  const meio = (el) => {
    const caixa = el.getBoundingClientRect();
    return [caixa.left + caixa.width / 2, caixa.top + caixa.height / 2];
  };

  /* ---------- copiar cupom ---------- */
  document.querySelectorAll("[data-copiar]").forEach((botao) => {
    const rotulo = botao.querySelector("[data-rotulo]");
    const original = rotulo.innerHTML;
    botao.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(botao.dataset.copiar);
        rotulo.textContent = "Copiado";
        botao.classList.add("copiado");
        festa(...meio(botao), 26);
      } catch {
        // Sem permissão: deixa o código selecionado para copiar à mão.
        getSelection().selectAllChildren(botao.firstElementChild);
        rotulo.textContent = "Selecionado";
      }
      setTimeout(() => {
        rotulo.innerHTML = original;
        botao.classList.remove("copiado");
      }, 2200);
    });
  });

  /* ---------- compartilhar ----------
     No celular abre a lista de apps; no computador segue o link do WhatsApp. */
  document.querySelectorAll("[data-compartilhar]").forEach((link) => {
    if (!navigator.share || !matchMedia("(pointer: coarse)").matches) return;
    link.addEventListener("click", (e) => {
      e.preventDefault();
      navigator.share({ title: link.dataset.titulo, text: link.dataset.texto }).catch(() => {});
    });
  });

  /* ---------- filtros ---------- */
  const filtros = document.querySelector("[data-filtros]");
  if (filtros) {
    const form = filtros.querySelector("form");
    if (matchMedia("(max-width: 860px)").matches) filtros.open = false;
    const enviar = () => {
      // Campo vazio não vai para o endereço: o link fica limpo para mandar.
      const query = new URLSearchParams();
      for (const [chave, valor] of new FormData(form)) if (valor) query.set(chave, valor);
      if (query.get("ordem") === "recentes") query.delete("ordem");
      location.search = query.toString();
    };
    form.addEventListener("change", enviar);
    form.addEventListener("submit", (e) => { e.preventDefault(); enviar(); });
  }

  /* ---------- barra de compra: só com o botão da página fora da tela ---------- */
  const barra = document.querySelector("[data-barra]");
  const principal = document.querySelector("[data-principal]");
  if (barra && principal && "IntersectionObserver" in window) {
    new IntersectionObserver(([visto]) => barra.classList.toggle("escondida", visto.isIntersecting))
      .observe(principal);
  }

  /* ---------- ao vivo ---------- */
  const vivo = document.querySelector("[data-vivo]");
  if (vivo) {
    const estado = document.querySelector("[data-vivo-estado]");
    const haQuanto = (iso) => {
      const min = Math.floor((Date.now() - new Date(iso)) / 60000);
      if (min < 1) return "agora";
      if (min < 60) return `há ${min} min`;
      return min < 1440 ? `há ${Math.floor(min / 60)} h` : null;
    };
    const relogio = () => vivo.querySelectorAll("[data-ha]").forEach((el) => {
      el.textContent = haQuanto(el.dateTime) ?? el.textContent;
    });

    // Copia uma linha que já está na página: o HTML tem uma fonte só, e o
    // texto que vem do servidor entra como texto.
    const linha = (oferta) => {
      const li = vivo.firstElementChild.cloneNode(true);
      li.dataset.id = oferta.id;
      li.querySelector("a").href = oferta.url;
      const foto = li.querySelector("[data-foto]");
      foto.replaceChildren();
      if (oferta.foto) {
        const img = new Image(56, 56);
        img.alt = "";
        img.src = oferta.foto;
        foto.append(img);
        vigiar(img);
      }
      li.querySelector(".vivo-titulo").textContent = oferta.titulo;
      const hora = document.createElement("time");
      hora.dateTime = oferta.quando;
      hora.dataset.ha = "";
      hora.textContent = haQuanto(oferta.quando) ?? "";
      li.querySelector(".vivo-quando").replaceChildren(hora, ` · ${oferta.loja}`);
      const preco = li.querySelector(".vivo-preco");
      preco.textContent = oferta.preco;
      if (oferta.desconto) {
        const queda = document.createElement("small");
        queda.textContent = `-${oferta.desconto}%`;
        preco.append(queda);
      }
      return li;
    };

    const buscar = async () => {
      relogio();
      if (document.hidden) return;
      try {
        const resposta = await fetch(vivo.dataset.vivo);
        if (!resposta.ok) return;
        const { ofertas } = await resposta.json();
        const naTela = new Set([...vivo.children].map((li) => li.dataset.id));
        const novas = ofertas.filter((oferta) => !naTela.has(oferta.id));
        // Da mais velha para a mais nova, com um respiro entre elas.
        novas.reverse().forEach((oferta, i) => setTimeout(() => {
          const li = linha(oferta);
          li.classList.add("chegou");
          vivo.prepend(li);
          if (vivo.children.length > ofertas.length) vivo.lastElementChild.remove();
        }, i * 700));
        if (novas.length) estado.textContent = novas.length === 1 ? "chegou 1 agora" : `chegaram ${novas.length} agora`;
      } catch {
        // Sem rede a lista fica como está e a próxima volta tenta de novo.
      }
    };
    setInterval(buscar, 45000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) buscar(); });
  }

  /* ---------- desafio ---------- */
  const jogo = document.querySelector("[data-jogo]");
  if (jogo) {
    const perguntas = [...jogo.querySelectorAll("fieldset")];
    jogo.classList.add("jogo-passo");
    perguntas[0].classList.add("na-vez");
    perguntas.forEach((pergunta, n) => {
      const resposta = pergunta.querySelector("[data-resposta]");
      const proxima = pergunta.querySelector("[data-proxima]");
      const rotulos = [...pergunta.querySelectorAll("label")];
      pergunta.addEventListener("change", (e) => {
        if (pergunta.classList.contains("respondida")) return;
        pergunta.classList.add("respondida");
        const certa = +pergunta.dataset.certa;
        const escolhida = rotulos.indexOf(e.target.closest("label"));
        rotulos[certa].classList.add("certa");
        if (escolhida !== certa) rotulos[escolhida].classList.add("errada");
        else festa(...meio(rotulos[certa]), 34);
        resposta.textContent = `${escolhida === certa ? "Acertou." : "Não foi dessa vez."} ${resposta.dataset.texto}`;
        // Trava as outras sem `disabled`, que tiraria a resposta do envio.
        rotulos.forEach((rotulo, i) => { if (i !== escolhida) rotulo.querySelector("input").disabled = true; });
        proxima.hidden = false;
        proxima.focus({ preventScroll: true });
        proxima.scrollIntoView({ block: "nearest", behavior: parado ? "auto" : "smooth" });
      });
      proxima.addEventListener("click", () => {
        if (n === perguntas.length - 1) { jogo.submit(); return; }
        pergunta.classList.remove("na-vez");
        perguntas[n + 1].classList.add("na-vez");
        perguntas[n + 1].querySelector("input").focus({ preventScroll: true });
        jogo.scrollIntoView();
      });
    });
  }

  const placar = document.querySelector("[data-placar]");
  if (placar) {
    if (+placar.dataset.placar >= 3) setTimeout(() => festa(innerWidth / 2, innerHeight / 3, 90), 350);
    // Dias seguidos: fica só neste navegador.
    try {
      const hoje = placar.dataset.dia;
      const guardado = JSON.parse(localStorage.getItem("desafio") || "{}");
      const ontem = new Date(new Date(`${hoje}T12:00:00Z`) - 864e5).toISOString().slice(0, 10);
      if (guardado.dia !== hoje) {
        guardado.seguidos = guardado.dia === ontem ? guardado.seguidos + 1 : 1;
        guardado.dia = hoje;
        localStorage.setItem("desafio", JSON.stringify(guardado));
      }
      if (guardado.seguidos > 1) {
        placar.querySelector("[data-sequencia]").textContent = `Você jogou ${guardado.seguidos} dias seguidos.`;
      }
    } catch { /* navegador sem armazenamento: só não conta a sequência */ }
  }

  /* ---------- a foto tocada vira a foto da página ---------- */
  document.addEventListener("click", (e) => {
    const link = !parado && e.target.closest(".oferta, .vivo-linha, a.ficha-foto, a.desafio-foto");
    const foto = link && (link.matches("[data-foto]") ? link : link.querySelector("[data-foto]"));
    if (!foto) return;
    const atual = document.querySelector(".pagina-oferta .detalhe-foto");
    if (atual) atual.style.viewTransitionName = "none";
    foto.style.viewTransitionName = "foto";
  });
})();
