/* =====================================================================
   Simulador ENADE — app.js (JavaScript puro, sem framework)

   Dados: window.QUESTOES e window.TEMAS (dados/questoes.js, gerado por
   preparar_dados.py).

   Progresso: um registro por questão
     { alternativa: "A".."E" | "", feita: bool, revisar: bool, dataHora: "AAAA-MM-DD HH:MM:SS" }
   guardado no localStorage (backup) e, quando conectado, num arquivo CSV
   via File System Access API (Chrome/Edge). O "handle" do arquivo fica no
   IndexedDB para reconectar com um clique nas próximas vezes.
   ===================================================================== */
"use strict";

(function () {
  // ------------------------------------------------------------------
  // Constantes e dados
  // ------------------------------------------------------------------
  const QUESTOES = Array.isArray(window.QUESTOES) ? window.QUESTOES : [];
  const TEMAS = window.TEMAS || {};
  const POR_ID = new Map(QUESTOES.map((q) => [q.id, q]));
  const ANOS = [...new Set(QUESTOES.map((q) => q.ano))].sort((a, b) => a - b);
  const NIVEIS = ["Básico", "Intermediário", "Avançado"];
  const TIPOS = ["Objetiva", "Discursiva"];
  const ALTERNATIVAS = ["A", "B", "C", "D", "E"];
  const NOME_CURSO = { CC: "Ciência da Computação", SI: "Sistemas de Informação" };
  const CHAVES = {
    config: "enade.config",
    tema: "enade.tema",
    progresso: "enade.progresso",
    sessao: "enade.sessao",
  };
  const CSV_COLUNAS = ["id", "curso", "ano", "questao", "tema_principal", "tipo", "nivel",
    "alternativa_marcada", "feita", "revisar", "data_hora"];
  const NOME_ARQUIVO = "progresso_enade.csv";
  const TEM_FSA = "showOpenFilePicker" in window && window.isSecureContext;

  // ------------------------------------------------------------------
  // Utilidades
  // ------------------------------------------------------------------
  const $ = (id) => document.getElementById(id);

  function el(tag, props, ...filhos) {
    const e = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === "class") e.className = v;
        else if (k === "text") e.textContent = v;
        else if (k === "dataset") Object.assign(e.dataset, v);
        else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
        else if (k in e && typeof v !== "string") e[k] = v;
        else e.setAttribute(k, v === true ? "" : v);
      }
    }
    for (const f of filhos.flat()) {
      if (f == null || f === false) continue;
      e.append(f instanceof Node ? f : document.createTextNode(String(f)));
    }
    return e;
  }

  const armazenamento = {
    ler(chave, padrao) {
      try {
        const v = localStorage.getItem(chave);
        return v == null ? padrao : JSON.parse(v);
      } catch (e) {
        return padrao;
      }
    },
    gravar(chave, valor) {
      try {
        localStorage.setItem(chave, JSON.stringify(valor));
      } catch (e) {
        /* armazenamento cheio ou bloqueado: segue sem backup */
      }
    },
    apagar(chave) {
      try { localStorage.removeItem(chave); } catch (e) { /* nada */ }
    },
  };

  function agora() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  function dataLegivel(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(s || "");
    return m ? `${m[3]}/${m[2]}/${m[1]} às ${m[4]}:${m[5]}` : s || "";
  }

  function semAcento(s) {
    return String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "");
  }

  function embaralhar(lista) {
    const a = lista.slice();
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  }

  function rotuloNumero(q) {
    return q.numero.startsWith("D") ? `Discursiva ${q.numero.slice(1)}` : `Questão ${q.numero}`;
  }

  function rotuloTema(t) {
    return t ? `${t.num} · ${t.nome}` : "";
  }

  let timerToast = null;
  function toast(msg, erro) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.toggle("erro", !!erro);
    t.hidden = false;
    clearTimeout(timerToast);
    timerToast = setTimeout(() => { t.hidden = true; }, erro ? 6000 : 2800);
  }

  // ------------------------------------------------------------------
  // Estado
  // ------------------------------------------------------------------
  function configPadrao() {
    return {
      curso: "CC",
      temas: { CC: null, SI: null }, // null = todos os temas
      anos: ANOS.slice(),
      niveis: NIVEIS.slice(),
      tipos: TIPOS.slice(),
      secundario: false,
      esconderFeitas: false,
      soRevisar: false,
      aleatoria: false,
    };
  }

  const config = Object.assign(configPadrao(), armazenamento.ler(CHAVES.config, {}));
  config.temas = Object.assign({ CC: null, SI: null }, config.temas || {});
  if (!NOME_CURSO[config.curso]) config.curso = "CC";

  /** @type {Object<string, {alternativa:string, feita:boolean, revisar:boolean, dataHora:string, meta?:object}>} */
  let progresso = armazenamento.ler(CHAVES.progresso, {}) || {};
  let sessao = armazenamento.ler(CHAVES.sessao, null);

  function salvarConfig() { armazenamento.gravar(CHAVES.config, config); }
  function salvarSessao() { armazenamento.gravar(CHAVES.sessao, sessao); }

  const estado = (id) => progresso[id] || { alternativa: "", feita: false, revisar: false, dataHora: "" };

  // ------------------------------------------------------------------
  // Filtros
  // ------------------------------------------------------------------
  function casaTema(q, temasSel, secundario) {
    if (!temasSel) return true;
    if (q.temasPrincipais.some((t) => temasSel.has(t.num))) return true;
    return secundario && q.temasSecundarios.some((t) => temasSel.has(t.num));
  }

  /** Questões que atendem à configuração. opcoes.semTema/semEstado ignoram partes do filtro. */
  function filtrar(cfg, opcoes = {}) {
    const temas = cfg.temas[cfg.curso] ? new Set(cfg.temas[cfg.curso]) : null;
    const anos = new Set(cfg.anos);
    const niveis = new Set(cfg.niveis);
    const tipos = new Set(cfg.tipos);
    return QUESTOES.filter((q) => {
      if (q.curso !== cfg.curso) return false;
      if (!anos.has(q.ano) || !niveis.has(q.nivel) || !tipos.has(q.tipo)) return false;
      if (!opcoes.semTema && !casaTema(q, temas, cfg.secundario)) return false;
      if (!opcoes.semEstado) {
        const e = estado(q.id);
        if (cfg.esconderFeitas && e.feita) return false;
        if (cfg.soRevisar && !e.revisar) return false;
      }
      return true;
    });
  }

  // ------------------------------------------------------------------
  // Tela de configuração
  // ------------------------------------------------------------------
  function criarChips(container, valores, selecionados, rotulo, aoMudar) {
    container.replaceChildren();
    for (const v of valores) {
      const input = el("input", { type: "checkbox", value: String(v), checked: selecionados.includes(v) });
      input.addEventListener("change", () => aoMudar(v, input.checked));
      container.append(el("label", { class: "chip" }, input, el("span", { text: rotulo ? rotulo(v) : String(v) })));
    }
  }

  function montarConfig() {
    // curso
    for (const r of document.querySelectorAll('input[name="curso"]')) {
      r.checked = r.value === config.curso;
      r.onchange = () => {
        config.curso = r.value;
        salvarConfig();
        atualizarConfig();
      };
    }
    // anos
    criarChips($("lista-anos"), ANOS, config.anos, null, (v, marcado) => {
      config.anos = marcado ? [...new Set([...config.anos, v])] : config.anos.filter((x) => x !== v);
      salvarConfig();
      atualizarConfig();
    });
    $("anos-todos").onchange = (ev) => {
      config.anos = ev.target.checked ? ANOS.slice() : [];
      salvarConfig();
      atualizarConfig();
    };
    // níveis e tipos
    criarChips($("lista-niveis"), NIVEIS, config.niveis, null, (v, marcado) => {
      config.niveis = marcado ? [...new Set([...config.niveis, v])] : config.niveis.filter((x) => x !== v);
      salvarConfig();
      atualizarConfig();
    });
    criarChips($("lista-tipos"), TIPOS, config.tipos, null, (v, marcado) => {
      config.tipos = marcado ? [...new Set([...config.tipos, v])] : config.tipos.filter((x) => x !== v);
      salvarConfig();
      atualizarConfig();
    });
    // opções
    const opcoes = { "op-secundario": "secundario", "op-esconder-feitas": "esconderFeitas",
      "op-so-revisar": "soRevisar", "op-aleatoria": "aleatoria" };
    for (const [id, chave] of Object.entries(opcoes)) {
      $(id).checked = !!config[chave];
      $(id).onchange = (ev) => {
        config[chave] = ev.target.checked;
        salvarConfig();
        atualizarConfig();
      };
    }
    $("temas-todos").onchange = (ev) => {
      config.temas[config.curso] = ev.target.checked ? null : [];
      salvarConfig();
      atualizarConfig();
    };
    atualizarConfig();
  }

  function marcarTodos(caixa, total, marcados) {
    caixa.checked = total > 0 && marcados === total;
    caixa.indeterminate = marcados > 0 && marcados < total;
  }

  function atualizarConfig() {
    const curso = config.curso;
    const temasCurso = TEMAS[curso] || [];
    const selecionados = config.temas[curso]; // null = todos

    // anos/níveis/tipos (sincroniza os chips com o estado)
    for (const [cont, lista] of [["lista-anos", config.anos], ["lista-niveis", config.niveis], ["lista-tipos", config.tipos]]) {
      for (const inp of $(cont).querySelectorAll("input")) {
        const v = cont === "lista-anos" ? Number(inp.value) : inp.value;
        inp.checked = lista.includes(v);
      }
    }
    marcarTodos($("anos-todos"), ANOS.length, config.anos.length);

    // resumo do curso
    const doCurso = QUESTOES.filter((q) => q.curso === curso);
    const feitas = doCurso.filter((q) => estado(q.id).feita).length;
    const revisar = doCurso.filter((q) => estado(q.id).revisar).length;
    $("resumo-curso").textContent = `${doCurso.length} questões no total · ${feitas} feitas · ${revisar} para revisar`;

    // temas: contagem respeita anos/nível/tipo e a opção de tema secundário
    const base = filtrar(config, { semTema: true, semEstado: true });
    const lista = $("lista-temas");
    lista.replaceChildren();
    let marcados = 0;
    for (const t of temasCurso) {
      const qs = base.filter((q) => casaTema(q, new Set([t.num]), config.secundario));
      const feitasT = qs.filter((q) => estado(q.id).feita).length;
      const marcado = selecionados === null || selecionados.includes(t.num);
      if (marcado) marcados++;
      const input = el("input", { type: "checkbox", checked: marcado });
      input.addEventListener("change", () => {
        let atual = config.temas[curso] === null ? temasCurso.map((x) => x.num) : config.temas[curso].slice();
        atual = input.checked ? [...new Set([...atual, t.num])] : atual.filter((x) => x !== t.num);
        config.temas[curso] = atual.length === temasCurso.length ? null : atual;
        salvarConfig();
        atualizarConfig();
      });
      const pct = qs.length ? Math.round((100 * feitasT) / qs.length) : 0;
      lista.append(el("label", { class: "tema" + (qs.length ? "" : " vazio"), title: `${feitasT} de ${qs.length} feitas` },
        input,
        el("span", { class: "num", text: t.num }),
        el("span", { text: t.nome }),
        el("span", { class: "contagem" },
          el("b", { text: String(qs.length) }), qs.length === 1 ? " questão · " : " questões · ",
          `${feitasT} feita${feitasT === 1 ? "" : "s"}`,
          el("span", { class: "mini-barra" }, el("i", { style: `width:${pct}%` })))));
    }
    marcarTodos($("temas-todos"), temasCurso.length, marcados);

    // contagem final
    const resultado = filtrar(config);
    const n = resultado.length;
    $("contagem-filtro").textContent = n === 1 ? "1 questão" : `${n} questões`;
    const obj = resultado.filter((q) => q.tipo === "Objetiva").length;
    const jaFeitas = resultado.filter((q) => estado(q.id).feita).length;
    let detalhe = n ? `(${obj} objetivas · ${n - obj} discursivas · ${jaFeitas} já feitas)` : "";
    if (!n) {
      if (!config.anos.length) detalhe = "— selecione pelo menos um ano";
      else if (config.temas[curso] && !config.temas[curso].length) detalhe = "— selecione pelo menos um tema";
      else if (!config.niveis.length || !config.tipos.length) detalhe = "— selecione nível e tipo";
    }
    $("contagem-detalhe").textContent = detalhe;
    $("btn-iniciar").disabled = n === 0;

    // simulado em andamento
    const andamento = sessao && sessao.ids && sessao.ids.length && sessao.idx < sessao.ids.length;
    $("bloco-continuar").hidden = !andamento;
    if (andamento) {
      $("texto-continuar").textContent =
        `Simulado em andamento: questão ${sessao.idx + 1} de ${sessao.ids.length}.`;
    }
  }

  // ------------------------------------------------------------------
  // Navegação entre telas
  // ------------------------------------------------------------------
  function mostrarTela(nome) {
    for (const t of ["config", "simulado", "resumo"]) $(`tela-${t}`).hidden = t !== nome;
    window.scrollTo({ top: 0 });
    if (nome === "config") atualizarConfig();
  }

  function iniciarSimulado(ids, titulo) {
    if (!ids.length) {
      toast("Nenhuma questão para este simulado.");
      return;
    }
    sessao = { ids, idx: 0, puladas: [], titulo: titulo || "", criada: agora() };
    salvarSessao();
    mostrarTela("simulado");
    renderQuestao();
  }

  function iniciarPelosFiltros() {
    let qs = filtrar(config);
    if (config.aleatoria) qs = embaralhar(qs);
    iniciarSimulado(qs.map((q) => q.id));
  }

  // ------------------------------------------------------------------
  // Tela do simulado
  // ------------------------------------------------------------------
  function questaoAtual() {
    return sessao ? POR_ID.get(sessao.ids[sessao.idx]) : null;
  }

  function renderQuestao() {
    const q = questaoAtual();
    if (!q) {
      mostrarTela("config");
      return;
    }
    const total = sessao.ids.length;
    $("texto-progresso").textContent = `Questão ${sessao.idx + 1} de ${total}`;
    $("barra-progresso").style.width = `${(100 * (sessao.idx + 1)) / total}%`;

    // cabeçalho
    const meta = $("meta-questao");
    meta.replaceChildren(
      el("span", { class: "etiqueta forte", text: `${q.curso} · ${q.ano}` }),
      el("span", { class: "etiqueta forte", text: rotuloNumero(q) }),
      el("span", { class: "etiqueta", text: q.tipo }),
      el("span", { class: `etiqueta nivel-${q.nivel}`, text: q.nivel }),
      ...q.temasPrincipais.map((t) => el("span", { class: "etiqueta tema-principal", title: "Tema principal", text: rotuloTema(t) })),
      ...q.temasSecundarios.map((t) => el("span", { class: "etiqueta secundario", title: "Tema secundário", text: "+ " + rotuloTema(t) })),
      q.formato ? el("span", { class: "etiqueta secundario", title: "Formato", text: q.formato }) : null,
    );

    // tópico (escondido por padrão)
    $("bloco-topico").open = false;
    $("bloco-topico").hidden = !q.topico;
    $("texto-topico").textContent = q.topico || "";

    // imagens
    const folha = $("folha-questao");
    folha.replaceChildren();
    if (q.imagens && q.imagens.length) {
      q.imagens.forEach((src, i) => {
        folha.append(el("img", {
          src, alt: `${rotuloNumero(q)} de ${q.ano} — parte ${i + 1}`, loading: "eager",
          onclick: () => abrirZoom(q),
          onerror: (ev) => { ev.target.replaceWith(avisoSemImagem(q, `Imagem não encontrada: ${src}`)); },
        }));
      });
    } else {
      folha.append(avisoSemImagem(q));
    }
    preCarregar(sessao.idx + 1);

    renderEstado();
  }

  function avisoSemImagem(q, detalhe) {
    const pagina = q.pagina ? `página ${q.pagina}` : "página não identificada";
    const caixa = el("div", { class: "sem-imagem" },
      el("strong", { text: "Recorte desta questão não disponível." }),
      el("p", { text: `Veja a ${pagina} da prova de ${q.ano} (${NOME_CURSO[q.curso]}).` }),
      detalhe ? el("p", { class: "mini", text: detalhe }) : null);
    if (q.pdf) {
      const href = q.pdf + (q.pagina ? `#page=${q.pagina}` : "");
      caixa.append(el("p", {}, el("a", { href, target: "_blank", rel: "noopener", text: "Abrir o PDF da prova" })));
    }
    return caixa;
  }

  function preCarregar(idx) {
    if (!sessao || idx >= sessao.ids.length) return;
    const q = POR_ID.get(sessao.ids[idx]);
    for (const src of (q && q.imagens) || []) {
      const img = new Image();
      img.src = src;
    }
  }

  function renderEstado() {
    const q = questaoAtual();
    if (!q) return;
    const e = estado(q.id);

    // indicador "já feita"
    const aviso = $("ja-feita");
    if (e.feita) {
      const alt = e.alternativa ? ` — você marcou <b>${e.alternativa}</b>` : "";
      aviso.innerHTML = `✓ Questão já feita${alt}${e.dataHora ? ` em ${dataLegivel(e.dataHora)}` : ""}.`;
      aviso.hidden = false;
    } else {
      aviso.hidden = true;
    }

    // respostas
    const resp = $("respostas");
    resp.replaceChildren();
    if (q.tipo === "Objetiva") {
      resp.append(el("span", { class: "rotulo", text: "Alternativa:" }));
      for (const a of ALTERNATIVAS) {
        resp.append(el("button", {
          class: "alt" + (e.alternativa === a ? " marcada" : ""),
          title: e.alternativa === a ? `Desmarcar ${a}` : `Marcar ${a} (tecla ${a})`,
          "aria-pressed": e.alternativa === a ? "true" : "false",
          text: a,
          onclick: () => marcarAlternativa(a),
        }));
      }
    } else {
      resp.append(el("button", {
        class: "btn btn-feita" + (e.feita ? " marcada" : ""),
        "aria-pressed": e.feita ? "true" : "false",
        title: "Marcar/desmarcar como feita (F)",
        text: e.feita ? "✓ Feita" : "Marcar como feita",
        onclick: alternarFeita,
      }));
    }
    const rev = $("btn-revisar");
    rev.classList.toggle("marcada", !!e.revisar);
    rev.textContent = e.revisar ? "★ Para revisar" : "☆ Revisar";
    rev.setAttribute("aria-pressed", e.revisar ? "true" : "false");

    // navegação
    $("btn-anterior").disabled = sessao.idx === 0;
    const ultima = sessao.idx === sessao.ids.length - 1;
    $("btn-proxima").textContent = ultima ? "Ver resumo →" : "Próxima →";
  }

  function atualizarRegistro(id, mudancas) {
    const atual = estado(id);
    progresso[id] = Object.assign({}, atual, mudancas, { dataHora: agora() });
    if (progresso[id].feita && sessao) sessao.puladas = sessao.puladas.filter((x) => x !== id);
    persistir();
    renderEstado();
  }

  function marcarAlternativa(a) {
    const q = questaoAtual();
    if (!q || q.tipo !== "Objetiva") return;
    const e = estado(q.id);
    if (e.alternativa === a) atualizarRegistro(q.id, { alternativa: "", feita: false });
    else atualizarRegistro(q.id, { alternativa: a, feita: true });
  }

  function alternarFeita() {
    const q = questaoAtual();
    if (!q) return;
    const e = estado(q.id);
    atualizarRegistro(q.id, { feita: !e.feita, alternativa: e.feita ? "" : e.alternativa });
  }

  function alternarRevisar() {
    const q = questaoAtual();
    if (!q) return;
    atualizarRegistro(q.id, { revisar: !estado(q.id).revisar });
  }

  function irPara(idx) {
    if (!sessao) return;
    if (idx >= sessao.ids.length) {
      mostrarResumo();
      return;
    }
    sessao.idx = Math.max(0, idx);
    salvarSessao();
    renderQuestao();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function pular() {
    const q = questaoAtual();
    if (!q) return;
    if (!estado(q.id).feita && !sessao.puladas.includes(q.id)) sessao.puladas.push(q.id);
    irPara(sessao.idx + 1);
  }

  // ------------------------------------------------------------------
  // Resumo
  // ------------------------------------------------------------------
  function mostrarResumo() {
    if (!sessao) return;
    sessao.idx = Math.min(sessao.idx, sessao.ids.length - 1);
    salvarSessao();
    const ids = sessao.ids;
    const feitas = ids.filter((id) => estado(id).feita);
    const puladas = sessao.puladas.filter((id) => !estado(id).feita);
    const revisar = ids.filter((id) => estado(id).revisar);
    const restantes = ids.filter((id) => !estado(id).feita && !puladas.includes(id));

    $("resumo-numeros").replaceChildren(
      ...[[ids.length, "no simulado"], [feitas.length, "feitas"], [puladas.length, "puladas"],
        [revisar.length, "para revisar"], [restantes.length, "não respondidas"]]
        .map(([n, t]) => el("div", { class: "numero" }, el("b", { text: String(n) }), el("span", { text: t }))));

    const listas = $("resumo-listas");
    listas.replaceChildren();
    const bloco = (titulo, lista) => {
      if (!lista.length) return;
      listas.append(el("h3", { text: `${titulo} (${lista.length})` }),
        el("div", { class: "lista-ids" }, lista.map((id) => {
          const q = POR_ID.get(id);
          const rot = q ? `${q.ano} · ${q.numero.startsWith("D") ? "D" + q.numero.slice(1) : "Q" + q.numero}` : id;
          return el("button", { title: "Ir para a questão", text: rot,
            onclick: () => { mostrarTela("simulado"); irPara(ids.indexOf(id)); } });
        })));
    };
    bloco("Puladas", puladas);
    bloco("Marcadas para revisar", revisar);
    bloco("Não respondidas", restantes);

    $("btn-refazer-puladas").disabled = !puladas.length;
    $("btn-so-revisar").disabled = !revisar.length;
    $("btn-refazer-puladas").onclick = () => iniciarSimulado(puladas.slice(), "puladas");
    $("btn-so-revisar").onclick = () => iniciarSimulado(revisar.slice(), "revisar");
    mostrarTela("resumo");
  }

  // ------------------------------------------------------------------
  // Zoom
  // ------------------------------------------------------------------
  let escalaZoom = 1;

  function abrirZoom(q) {
    const papel = $("zoom-papel");
    papel.replaceChildren(...q.imagens.map((src) => el("img", { src, alt: "", onclick: fecharZoom })));
    $("zoom").hidden = false;
    document.body.style.overflow = "hidden";
    escalaZoom = 1;
    const imgs = [...papel.querySelectorAll("img")];
    Promise.all(imgs.map((i) => (i.complete ? Promise.resolve() : new Promise((r) => { i.onload = r; i.onerror = r; }))))
      .then(ajustarZoom);
  }

  function aplicarZoom() {
    for (const img of $("zoom-papel").querySelectorAll("img")) {
      img.style.width = `${Math.round(img.naturalWidth * escalaZoom)}px`;
    }
    $("zoom-pct").textContent = `${Math.round(escalaZoom * 100)}%`;
  }

  function ajustarZoom() {
    const imgs = [...$("zoom-papel").querySelectorAll("img")];
    const maior = Math.max(1, ...imgs.map((i) => i.naturalWidth));
    escalaZoom = Math.min(2.5, Math.max(0.2, ($("zoom-area").clientWidth - 72) / maior));
    aplicarZoom();
  }

  function fecharZoom() {
    $("zoom").hidden = true;
    document.body.style.overflow = "";
  }

  // ------------------------------------------------------------------
  // CSV
  // ------------------------------------------------------------------
  function campoCsv(v) {
    const s = v == null ? "" : String(v);
    return /[;"\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }

  function gerarCsv() {
    const linhas = [CSV_COLUNAS.join(";")];
    const ids = Object.keys(progresso).sort();
    for (const id of ids) {
      const r = progresso[id];
      const q = POR_ID.get(id);
      const m = q
        ? { curso: q.curso, ano: q.ano, questao: q.numero, tema: q.temaPrincipal ? `${q.temaPrincipal.num} - ${q.temaPrincipal.nome}` : "", tipo: q.tipo, nivel: q.nivel }
        : Object.assign({ curso: "", ano: "", questao: "", tema: "", tipo: "", nivel: "" }, r.meta || {});
      linhas.push([id, m.curso, m.ano, m.questao, m.tema, m.tipo, m.nivel,
        r.alternativa || "", r.feita ? "sim" : "não", r.revisar ? "sim" : "não", r.dataHora || ""]
        .map(campoCsv).join(";"));
    }
    return "﻿" + linhas.join("\r\n") + "\r\n";
  }

  function lerCsv(texto) {
    texto = String(texto || "").replace(/^﻿/, "");
    const primeira = texto.split(/\r?\n/, 1)[0] || "";
    const sep = (primeira.match(/;/g) || []).length >= (primeira.match(/,/g) || []).length ? ";" : ",";
    const linhas = [];
    let linha = [], campo = "", aspas = false;
    for (let i = 0; i < texto.length; i++) {
      const c = texto[i];
      if (aspas) {
        if (c === '"') {
          if (texto[i + 1] === '"') { campo += '"'; i++; } else aspas = false;
        } else campo += c;
      } else if (c === '"') aspas = true;
      else if (c === sep) { linha.push(campo); campo = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && texto[i + 1] === "\n") i++;
        linha.push(campo); campo = "";
        if (linha.some((x) => x.trim() !== "")) linhas.push(linha);
        linha = [];
      } else campo += c;
    }
    linha.push(campo);
    if (linha.some((x) => x.trim() !== "")) linhas.push(linha);
    if (!linhas.length) return [];
    const cab = linhas[0].map((h) => semAcento(h).trim().toLowerCase());
    return linhas.slice(1).map((l) => Object.fromEntries(cab.map((h, i) => [h, (l[i] || "").trim()])));
  }

  function simNao(v) {
    return ["sim", "s", "1", "true", "x", "yes", "verdadeiro", "v"].includes(semAcento(v).trim().toLowerCase());
  }

  function normalizarData(s) {
    s = (s || "").trim();
    let m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(s);
    if (m) return `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}:${m[6] || "00"}`;
    m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?/.exec(s); // como o Excel salva
    if (m) {
      const p = (n) => String(n || 0).padStart(2, "0");
      return `${m[3]}-${p(m[2])}-${p(m[1])} ${p(m[4])}:${p(m[5])}:${p(m[6])}`;
    }
    return s;
  }

  /** Mescla registros do CSV no progresso: fica o mais recente de cada questão. */
  function mesclarCsv(registros) {
    let novos = 0, atualizados = 0;
    for (const r of registros) {
      const id = (r.id || "").trim();
      if (!id) continue;
      const alt = (r.alternativa_marcada || "").trim().toUpperCase();
      const rec = {
        alternativa: ALTERNATIVAS.includes(alt) ? alt : "",
        feita: r.feita !== undefined && r.feita !== "" ? simNao(r.feita) : ALTERNATIVAS.includes(alt),
        revisar: simNao(r.revisar || ""),
        dataHora: normalizarData(r.data_hora),
      };
      if (!POR_ID.has(id)) {
        rec.meta = { curso: r.curso, ano: r.ano, questao: r.questao, tema: r.tema_principal, tipo: r.tipo, nivel: r.nivel };
      }
      const local = progresso[id];
      if (!local) { progresso[id] = rec; novos++; }
      else if ((rec.dataHora || "") > (local.dataHora || "")) { progresso[id] = rec; atualizados++; }
    }
    return { novos, atualizados };
  }

  function baixarCsv() {
    const blob = new Blob([gerarCsv()], { type: "text/csv;charset=utf-8" });
    const a = el("a", { href: URL.createObjectURL(blob), download: NOME_ARQUIVO });
    document.body.append(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    toast("CSV exportado.");
  }

  // ------------------------------------------------------------------
  // IndexedDB (guarda o handle do arquivo)
  // ------------------------------------------------------------------
  function abrirBanco() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open("simulador-enade", 1);
      req.onupgradeneeded = () => req.result.createObjectStore("kv");
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  async function bancoOp(modo, fn) {
    const db = await abrirBanco();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("kv", modo);
      const req = fn(tx.objectStore("kv"));
      tx.oncomplete = () => { resolve(req && req.result); db.close(); };
      tx.onerror = () => { reject(tx.error); db.close(); };
    });
  }
  const idbLer = (k) => bancoOp("readonly", (s) => s.get(k));
  const idbGravar = (k, v) => bancoOp("readwrite", (s) => s.put(v, k));
  const idbApagar = (k) => bancoOp("readwrite", (s) => s.delete(k));

  // ------------------------------------------------------------------
  // Arquivo CSV via File System Access API
  // ------------------------------------------------------------------
  let arquivo = null;          // FileSystemFileHandle
  let arquivoLiberado = false; // permissão de escrita concedida nesta sessão
  let gravando = false, gravarDeNovo = false;

  function statusArquivo(tipo, texto) {
    const p = $("ponto-arquivo");
    p.className = "ponto" + (tipo ? " " + tipo : "");
    $("texto-arquivo").textContent = texto;
    $("status-arquivo").title = texto;
    $("btn-desconectar").disabled = !arquivo;
  }

  function persistir() {
    armazenamento.gravar(CHAVES.progresso, progresso);
    salvarSessao();
    gravarArquivo();
  }

  async function gravarArquivo() {
    if (!arquivo || !arquivoLiberado) return;
    if (gravando) { gravarDeNovo = true; return; }
    gravando = true;
    try {
      do {
        gravarDeNovo = false;
        const w = await arquivo.createWritable();
        await w.write(new Blob([gerarCsv()], { type: "text/csv;charset=utf-8" }));
        await w.close();
      } while (gravarDeNovo);
      statusArquivo("ok", `Salvando em ${arquivo.name}`);
    } catch (e) {
      console.error(e);
      statusArquivo("erro", `Falha ao gravar ${arquivo.name}`);
      toast(`Não consegui gravar ${arquivo.name} (está aberto no Excel?). O progresso continua salvo no navegador e será gravado na próxima alteração.`, true);
    } finally {
      gravando = false;
    }
  }

  /** Lê o CSV conectado, mescla com o progresso local e regrava. */
  async function sincronizarArquivo() {
    arquivoLiberado = true;
    $("btn-reconectar").hidden = true;
    try {
      const texto = await (await arquivo.getFile()).text();
      const { novos, atualizados } = mesclarCsv(lerCsv(texto));
      armazenamento.gravar(CHAVES.progresso, progresso);
      if (novos || atualizados) toast(`Progresso carregado de ${arquivo.name}: ${novos} novos, ${atualizados} atualizados.`);
    } catch (e) {
      console.error(e);
      toast(`Não consegui ler ${arquivo.name}.`, true);
    }
    await gravarArquivo();
    atualizarTudo();
  }

  async function iniciarArquivo() {
    if (!TEM_FSA) {
      for (const id of ["btn-abrir-csv", "btn-criar-csv", "btn-desconectar"]) $(id).disabled = true;
      statusArquivo("aviso", "Progresso salvo só no navegador");
      const aviso = $("aviso-fsa");
      aviso.innerHTML = window.isSecureContext
        ? "Este navegador não permite gravar direto no CSV. O progresso fica salvo no navegador; use <b>Arquivo CSV → Exportar/Importar</b>. Para gravação automática use Chrome ou Edge."
        : "Abra o simulador pelo <code>iniciar.bat</code> (endereço <code>http://localhost:8000</code>) para gravar direto no CSV. Enquanto isso, o progresso fica salvo no navegador.";
      aviso.hidden = false;
      return;
    }
    try {
      arquivo = (await idbLer("csv")) || null;
    } catch (e) {
      arquivo = null;
    }
    if (!arquivo) {
      statusArquivo("", "Nenhum CSV conectado");
      return;
    }
    let perm = "prompt";
    try { perm = await arquivo.queryPermission({ mode: "readwrite" }); } catch (e) { /* handle inválido */ }
    if (perm === "granted") {
      await sincronizarArquivo();
    } else {
      statusArquivo("aviso", `${arquivo.name}: clique em Reconectar`);
      $("btn-reconectar").hidden = false;
      $("btn-reconectar").title = `Liberar acesso a ${arquivo.name}`;
    }
  }

  async function reconectar() {
    if (!arquivo) return;
    try {
      const perm = await arquivo.requestPermission({ mode: "readwrite" });
      if (perm === "granted") await sincronizarArquivo();
      else toast("Permissão negada. O progresso continua salvo no navegador.", true);
    } catch (e) {
      console.error(e);
      toast("O arquivo não está mais acessível. Use Arquivo CSV → Abrir.", true);
    }
  }

  const tiposCsv = [{ description: "Planilha CSV", accept: { "text/csv": [".csv"] } }];

  async function conectar(h) {
    arquivo = h;
    try { await idbGravar("csv", h); } catch (e) { console.warn("Não guardei o handle no IndexedDB", e); }
    const perm = await h.requestPermission({ mode: "readwrite" });
    if (perm !== "granted") {
      toast("Sem permissão de escrita no arquivo.", true);
      statusArquivo("aviso", `${h.name}: clique em Reconectar`);
      $("btn-reconectar").hidden = false;
      return;
    }
    await sincronizarArquivo();
    toast(`Conectado a ${h.name}.`);
  }

  async function abrirCsv() {
    try {
      const [h] = await window.showOpenFilePicker({ types: tiposCsv, multiple: false });
      await conectar(h);
    } catch (e) {
      if (e.name !== "AbortError") { console.error(e); toast("Não foi possível abrir o arquivo.", true); }
    }
  }

  async function criarCsv() {
    try {
      const h = await window.showSaveFilePicker({ suggestedName: NOME_ARQUIVO, types: tiposCsv });
      await conectar(h); // se escolher um arquivo já existente, o conteúdo dele é mesclado antes de gravar
    } catch (e) {
      if (e.name !== "AbortError") { console.error(e); toast("Não foi possível criar o arquivo.", true); }
    }
  }

  async function desconectar() {
    try { await idbApagar("csv"); } catch (e) { /* nada */ }
    arquivo = null;
    arquivoLiberado = false;
    $("btn-reconectar").hidden = true;
    statusArquivo("", "Nenhum CSV conectado");
    toast("Arquivo desconectado. O progresso continua salvo no navegador.");
  }

  function importarCsv(arquivoEscolhido) {
    const leitor = new FileReader();
    leitor.onload = () => {
      const { novos, atualizados } = mesclarCsv(lerCsv(leitor.result));
      persistir();
      atualizarTudo();
      toast(`Importado: ${novos} novos, ${atualizados} atualizados.`);
    };
    leitor.onerror = () => toast("Não consegui ler o arquivo.", true);
    leitor.readAsText(arquivoEscolhido, "utf-8");
  }

  function atualizarTudo() {
    if (!$("tela-config").hidden) atualizarConfig();
    if (!$("tela-simulado").hidden) renderEstado();
    if (!$("tela-resumo").hidden) mostrarResumo();
  }

  // ------------------------------------------------------------------
  // Tema claro/escuro
  // ------------------------------------------------------------------
  function alternarTema() {
    const novo = document.documentElement.dataset.tema === "claro" ? "escuro" : "claro";
    document.documentElement.dataset.tema = novo;
    try { localStorage.setItem(CHAVES.tema, novo); } catch (e) { /* nada */ }
  }

  // ------------------------------------------------------------------
  // Eventos
  // ------------------------------------------------------------------
  function ligarEventos() {
    $("btn-tema").onclick = alternarTema;
    $("btn-iniciar").onclick = iniciarPelosFiltros;
    $("btn-continuar").onclick = () => { mostrarTela("simulado"); renderQuestao(); };
    $("btn-voltar-config").onclick = () => mostrarTela("config");
    $("btn-finalizar").onclick = mostrarResumo;
    $("btn-anterior").onclick = () => irPara(sessao.idx - 1);
    $("btn-proxima").onclick = () => irPara(sessao.idx + 1);
    $("btn-pular").onclick = pular;
    $("btn-revisar").onclick = alternarRevisar;
    $("btn-resumo-voltar").onclick = () => { mostrarTela("simulado"); renderQuestao(); };
    $("btn-nova-config").onclick = () => mostrarTela("config");

    // menu do CSV
    const menu = $("menu-lista"), botaoMenu = $("btn-menu-csv");
    const fecharMenu = () => { menu.hidden = true; botaoMenu.setAttribute("aria-expanded", "false"); };
    botaoMenu.onclick = (ev) => {
      ev.stopPropagation();
      menu.hidden = !menu.hidden;
      botaoMenu.setAttribute("aria-expanded", String(!menu.hidden));
    };
    document.addEventListener("click", (ev) => { if (!$("menu-csv").contains(ev.target)) fecharMenu(); });
    $("btn-abrir-csv").onclick = () => { fecharMenu(); abrirCsv(); };
    $("btn-criar-csv").onclick = () => { fecharMenu(); criarCsv(); };
    $("btn-exportar").onclick = () => { fecharMenu(); baixarCsv(); };
    $("btn-importar").onclick = () => { fecharMenu(); $("input-importar").click(); };
    $("btn-desconectar").onclick = () => { fecharMenu(); desconectar(); };
    $("btn-reconectar").onclick = reconectar;
    $("input-importar").onchange = (ev) => {
      const f = ev.target.files && ev.target.files[0];
      if (f) importarCsv(f);
      ev.target.value = "";
    };

    // zoom
    $("zoom-fechar").onclick = fecharZoom;
    $("zoom-mais").onclick = () => { escalaZoom = Math.min(4, escalaZoom * 1.25); aplicarZoom(); };
    $("zoom-menos").onclick = () => { escalaZoom = Math.max(0.2, escalaZoom / 1.25); aplicarZoom(); };
    $("zoom-ajustar").onclick = ajustarZoom;
    $("zoom-area").addEventListener("click", (ev) => { if (ev.target === $("zoom-area")) fecharZoom(); });

    // teclado
    document.addEventListener("keydown", (ev) => {
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const alvo = ev.target;
      if (alvo && (alvo.tagName === "INPUT" || alvo.tagName === "TEXTAREA" || alvo.isContentEditable)) return;
      if (!$("zoom").hidden) {
        if (ev.key === "Escape") fecharZoom();
        else if (ev.key === "+" || ev.key === "=") $("zoom-mais").click();
        else if (ev.key === "-") $("zoom-menos").click();
        return;
      }
      if (ev.key === "Escape") { $("menu-lista").hidden = true; return; }
      if ($("tela-simulado").hidden) return;
      const k = ev.key.toUpperCase();
      if (ev.key === "ArrowLeft") { if (sessao.idx > 0) irPara(sessao.idx - 1); }
      else if (ev.key === "ArrowRight") irPara(sessao.idx + 1);
      else if (ALTERNATIVAS.includes(k)) marcarAlternativa(k);
      else if (k === "F") { const q = questaoAtual(); if (q && q.tipo === "Discursiva") alternarFeita(); }
      else if (k === "R") alternarRevisar();
      else return;
      ev.preventDefault();
    });

    // outra aba mudou o progresso: recarrega
    window.addEventListener("storage", (ev) => {
      if (ev.key === CHAVES.progresso) {
        progresso = armazenamento.ler(CHAVES.progresso, {}) || {};
        atualizarTudo();
      }
    });
  }

  // ------------------------------------------------------------------
  // Início
  // ------------------------------------------------------------------
  function iniciar() {
    if (!QUESTOES.length) $("aviso-sem-dados").hidden = false;
    // sessão salva que aponta para questões que não existem mais
    if (sessao && (!Array.isArray(sessao.ids) || !sessao.ids.every((id) => POR_ID.has(id)))) {
      sessao = null;
      armazenamento.apagar(CHAVES.sessao);
    }
    ligarEventos();
    montarConfig();
    mostrarTela("config");
    iniciarArquivo();
  }

  iniciar();
})();
