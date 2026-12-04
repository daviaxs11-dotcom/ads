import streamlit as st

from modules.page_manager import (
    PLATFORMS,
    seed_default_pages,
    list_pages,
    save_page,
    page_queue,
    matching_pages,
    enqueue_for_pages,
)
from modules.integrations import (
    ensure_integrations, list_integrations, assign_page, assigned_integration,
    sync_pages_from_integrations, integration_usage, integration_sources,
    _page_ids_from_integration,
)
from modules.db import publications, product


PLATFORM_ICONS = {
    "Facebook": "🔵",
    "Instagram": "📸",
    "YouTube": "▶️",
}


def _inject_styles():
    st.markdown(
        """
        <style>
        .page-hero {
            padding: 1.35rem 1.5rem;
            border: 1px solid rgba(128,128,128,.22);
            border-radius: 18px;
            background: linear-gradient(115deg, rgba(74,112,160,.13), rgba(120,90,160,.07));
            margin: .25rem 0 1.2rem 0;
        }
        .page-hero-kicker {
            font-size: .76rem;
            letter-spacing: .12em;
            text-transform: uppercase;
            opacity: .72;
            font-weight: 700;
            margin-bottom: .35rem;
        }
        .page-hero h1 {
            margin: 0;
            padding: 0;
            font-size: 1.8rem;
            font-weight: 750;
        }
        .page-hero p {
            margin: .45rem 0 0 0;
            opacity: .78;
            font-size: .96rem;
        }
        .section-eyebrow {
            font-size: .72rem;
            text-transform: uppercase;
            letter-spacing: .1em;
            opacity: .65;
            font-weight: 750;
            margin-bottom: .2rem;
        }
        .platform-card {
            border: 1px solid rgba(128,128,128,.22);
            border-radius: 15px;
            padding: 1rem 1.05rem;
            min-height: 116px;
            background: rgba(128,128,128,.045);
        }
        .platform-card .platform-name {
            font-size: .88rem;
            opacity: .76;
            font-weight: 650;
        }
        .platform-card .platform-count {
            font-size: 1.75rem;
            line-height: 1.25;
            font-weight: 780;
            margin: .18rem 0;
        }
        .platform-card .platform-detail {
            font-size: .78rem;
            opacity: .7;
        }
        .destination-card {
            border: 1px solid rgba(128,128,128,.2);
            border-radius: 12px;
            padding: .8rem .95rem;
            margin-bottom: .55rem;
            background: rgba(128,128,128,.035);
        }
        .destination-title {
            font-weight: 700;
            margin-bottom: .12rem;
        }
        .destination-sub {
            font-size: .8rem;
            opacity: .72;
        }
        div[data-testid="stMetric"] {
            border: 1px solid rgba(128,128,128,.18);
            border-radius: 13px;
            padding: .75rem .9rem;
            background: rgba(128,128,128,.035);
        }
        .stTabs [data-baseweb="tab-list"] {
            gap: .35rem;
        }
        .stTabs [data-baseweb="tab"] {
            border-radius: 9px 9px 0 0;
            padding-left: 1rem;
            padding-right: 1rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_page_manager():
    """Renderiza o gerenciamento dos 15 destinos (usado na tela Configurações)."""
    _inject_styles()
    seed_default_pages()
    ensure_integrations()
    # Mantém os IDs dos destinos Meta alinhados com o secrets.toml (ou banco) da integração vinculada.
    sync_pages_from_integrations()
    pages = list_pages()



    def credential_state(page):
        integration = assigned_integration(page)
        if not integration:
            return False
        if page["platform"] == "Facebook":
            return bool(integration.get("meta_access_token") and integration.get("meta_page_id"))
        if page["platform"] == "Instagram":
            return bool(integration.get("meta_access_token") and integration.get("instagram_user_id"))
        return bool(integration.get("google_client_id") and integration.get("google_client_secret"))


    def integration_label(item, platform=None):
        if item is None:
            return "Sem integração"
        parts = [f'Meta {item["slot"]} · {item["name"]}']
        if item.get("meta_page_id"):
            parts.append(f'Página {item["meta_page_id"]}')
        if item.get("instagram_user_id"):
            parts.append(f'IG {item["instagram_user_id"]}')
        if not item.get("meta_access_token"):
            parts.append("sem token")
        return " · ".join(parts)


    def page_label(page):
        state = "Ativa" if page.get("enabled") else "Pausada"
        return f'{page["niche"]} · {page["name"]} — {state}'


    # ---------------------------------------------------------------------
    # Cabeçalho e visão geral
    # ---------------------------------------------------------------------
    st.header("Páginas e canais — 15 destinos")
    st.caption(
        "Organize os destinos, vincule as integrações Meta/YouTube cadastradas acima "
        "e distribua o mesmo conteúdo entre páginas diferentes, sem bloqueio por nicho."
    )

    total = len(pages)
    active = sum(bool(p.get("enabled")) for p in pages)
    paused = total - active
    configured = sum(credential_state(p) for p in pages)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Destinos cadastrados", total, "Meta + YouTube")
    m2.metric("Destinos ativos", active)
    m3.metric("Pausados", paused)
    m4.metric("Com credenciais", configured, f"de {total}")

    st.markdown('<div class="section-eyebrow">Visão por plataforma</div>', unsafe_allow_html=True)
    platform_cols = st.columns(3)
    for col, platform in zip(platform_cols, PLATFORMS):
        group = [p for p in pages if p["platform"] == platform]
        group_active = sum(bool(p.get("enabled")) for p in group)
        col.markdown(
            f"""
            <div class="platform-card">
              <div class="platform-name">{PLATFORM_ICONS.get(platform, "🌐")} {platform}</div>
              <div class="platform-count">{len(group)} <span style="font-size:.9rem;font-weight:550;opacity:.65">destinos</span></div>
              <div class="platform-detail">{group_active} ativos · {len(group) - group_active} pausados</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.write("")

    # ---------------------------------------------------------------------
    # Seleção de destino compartilhada entre as abas
    # ---------------------------------------------------------------------
    if not pages:
        st.warning("Nenhum destino foi encontrado. Verifique a inicialização do gerenciador.")
        return

    platform = st.selectbox(
        "Plataforma para gerenciar",
        list(PLATFORMS),
        format_func=lambda p: f'{PLATFORM_ICONS.get(p, "🌐")}  {p}',
        key="managed_platform",
    )
    subset = [p for p in pages if p["platform"] == platform]

    if not subset:
        st.warning(f"Nenhum destino cadastrado para {platform}.")
        return

    selected = st.selectbox(
        "Página ou canal",
        subset,
        format_func=page_label,
        key="managed_destination",
    )
    selected_id = selected["id"] if selected else None

    tab_overview, tab_config, tab_distribution, tab_queue = st.tabs(
        ["Visão geral", "Configuração", "Distribuição", "Fila do destino"]
    )

    # ---------------------------------------------------------------------
    # Aba: visão geral dos cinco destinos da plataforma
    # ---------------------------------------------------------------------
    with tab_overview:
        st.subheader(f"{PLATFORM_ICONS.get(platform, '🌐')} Destinos de {platform}")
        st.caption("Selecione uma página acima para editar suas informações e credenciais.")

        if platform in ("Facebook", "Instagram"):
            usage = integration_usage()
            meta_items = list_integrations("Meta")
            st.markdown("##### Páginas disponíveis nas integrações Meta")
            st.caption("Vêm do .streamlit/secrets.toml ([meta_1] a [meta_5]) e, quando não definidas lá, do banco.")
            rows = []
            for it in meta_items:
                from_secrets = integration_sources("Meta", it["slot"])
                used = [u["name"] for u in usage.get(it["id"], [])]
                rows.append({
                    "Integração": f'Meta {it["slot"]} · {it["name"]}',
                    "ID da Página": it.get("meta_page_id") or "—",
                    "ID do Instagram": it.get("instagram_user_id") or "—",
                    "Token": "sim" if it.get("meta_access_token") else "não",
                    "Origem": "secrets.toml" if from_secrets else "banco",
                    "Usada por": ", ".join(used) if used else "livre",
                })
            st.dataframe(rows, use_container_width=True, hide_index=True)
            free = [r for r in rows if r["Usada por"] == "livre" and r["ID da Página"] != "—"]
            if free:
                st.info(f"{len(free)} integração(ões) com página disponível ainda sem destino. "
                        "Vincule em Configuração.")
            st.write("")

        for page in subset:
            status_text = "ATIVA" if page.get("enabled") else "PAUSADA"
            status_color = "#23845b" if page.get("enabled") else "#a66b20"
            cred_text = "Credencial cadastrada" if credential_state(page) else "Credencial pendente"
            st.markdown(
                f"""
                <div class="destination-card">
                  <div style="display:flex;justify-content:space-between;gap:1rem;align-items:center;flex-wrap:wrap">
                    <div>
                      <div class="destination-title">{page["niche"]}</div>
                      <div class="destination-sub">{page["name"]} · {cred_text}</div>
                    </div>
                    <div style="font-size:.72rem;font-weight:800;letter-spacing:.06em;color:{status_color}">
                      {status_text}
                    </div>
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    # ---------------------------------------------------------------------
    # Aba: edição de uma página/canal
    # ---------------------------------------------------------------------
    with tab_config:
        st.subheader("Configuração do destino")
        st.caption(f'{platform} · {selected["niche"]}')
        st.info(
            "As credenciais são mantidas em integrações compartilháveis: uma integração Meta "
            "pode atender destinos Facebook e Instagram; cada canal YouTube usa uma integração própria."
        )

        # Integração escolhida fora do formulário para que os IDs reflitam a escolha na hora.
        current_integration = assigned_integration(selected)
        if platform in ("Facebook", "Instagram"):
            needed = "meta_page_id" if platform == "Facebook" else "instagram_user_id"
            usage_map = integration_usage((platform,))
            options = [None] + [
                it for it in list_integrations("Meta")
                if it.get(needed) or it["id"] == (current_integration or {}).get("id")
            ]
            selected_integration_id = st.selectbox(
                "Integração Meta deste destino",
                options,
                index=next((i for i, item in enumerate(options)
                            if (item or {}).get("id") == (current_integration or {}).get("id")), 0),
                format_func=integration_label,
                key=f"integration_pick_{selected['id']}",
                help="Mostra apenas integrações que possuem o ID necessário para esta plataforma (definido no secrets.toml ou no banco).",
            )
            if selected_integration_id:
                inherited = _page_ids_from_integration(platform, selected_integration_id)
                others = [u["name"] for u in usage_map.get(selected_integration_id["id"], [])
                          if u["id"] != selected["id"]]
                if others:
                    st.warning("Esta página/conta já é usada por: " + ", ".join(others)
                               + ". Publicar nos dois destinos duplicaria o conteúdo na mesma conta.")
                if not selected_integration_id.get("meta_access_token"):
                    st.warning("A integração escolhida não tem token configurado.")
            else:
                inherited = {}
        else:
            options = [None] + list_integrations("YouTube")
            selected_integration_id = st.selectbox(
                "Integração OAuth do YouTube",
                options,
                index=next((i for i, item in enumerate(options)
                            if (item or {}).get("id") == (current_integration or {}).get("id")), 0),
                format_func=lambda item: "Sem integração" if item is None else
                    f'YouTube {item["slot"]} · {item["name"]}'
                    + (f' · {item["youtube_channel_name"]}' if item.get("youtube_channel_name") else " · não autorizado"),
                key=f"integration_pick_{selected['id']}",
                help="Cada canal usa uma das cinco integrações OAuth independentes.",
            )
            inherited = {}

        with st.form(f'page_form_{selected["id"]}', clear_on_submit=False):
            st.markdown("#### 1. Identificação")
            name = st.text_input("Nome da página ou canal", selected["name"])
            external_id = st.text_input(
                "ID da Página Facebook ou canal YouTube",
                inherited.get("external_id") or selected.get("external_id") or "",
                disabled="external_id" in inherited,
                help=(
                    "Facebook: Page ID. YouTube: Channel ID (informativo; "
                    "a autorização OAuth identifica o canal autorizado)."
                ),
            )

            ig_id = ""
            if platform == "Instagram":
                ig_id = st.text_input(
                    "Instagram Professional Account ID",
                    inherited.get("instagram_user_id") or selected.get("instagram_user_id") or "",
                    disabled="instagram_user_id" in inherited,
                )

            st.markdown("#### 2. Segmentação do conteúdo")
            keywords = st.text_area(
                "Palavras-chave do nicho",
                selected.get("keywords") or "",
                height=100,
                help="Separe os termos por vírgula. Eles são usados para identificar destinos compatíveis.",
            )
            description = st.text_area(
                "Descrição personalizada / instruções",
                selected.get("description_template") or "",
                height=130,
                help="Instruções específicas para adaptar o texto do anúncio a este destino.",
            )
            hashtags = st.text_input(
                "Hashtags padrão",
                selected.get("hashtags") or "",
            )

            st.markdown("#### 3. Integração de credenciais")
            st.caption("Escolhida acima do formulário; os IDs são herdados dela.")

            st.markdown("#### 4. Publicação")
            enabled = st.toggle(
                "Destino ativo",
                value=bool(selected["enabled"]),
                help="Destinos pausados não devem receber novas publicações pela distribuição.",
            )

            submitted = st.form_submit_button(
                "Salvar configuração",
                type="primary",
                use_container_width=True,
            )

            if submitted:
                if not name.strip():
                    st.error("Informe o nome da página ou canal.")
                else:
                    values = dict(
                        name=name.strip(),
                        external_id=(inherited.get("external_id") or external_id).strip(),
                        keywords=keywords,
                        description_template=description,
                        hashtags=hashtags,
                        enabled=enabled,
                    )
                    if platform == "Instagram":
                        values["instagram_user_id"] = (inherited.get("instagram_user_id") or ig_id).strip()

                    save_page(selected["id"], **values)
                    assign_page(selected["id"], selected_integration_id["id"] if selected_integration_id else None)
                    st.success("Configuração salva com sucesso.")
                    st.rerun()

    # ---------------------------------------------------------------------
    # Aba: distribuição de uma publicação
    # ---------------------------------------------------------------------
    with tab_distribution:
        st.subheader("Distribuir publicação")
        st.caption(
            "O sistema identifica os destinos ativos cujas palavras-chave combinam "
            "com o produto selecionado."
        )

        source_rows = [
            row for row in publications(limit=300)
            if row.get("status") not in ("Reprovado",)
        ]

        if source_rows:
            chosen = st.selectbox(
                "Publicação de origem",
                source_rows,
                format_func=lambda r: (
                    f'#{r["id"]} · {r.get("product_title") or "Produto"} · '
                    f'{r["channel"]} · {r["status"]}'
                ),
                key="source_publication_for_page_routing",
            )

            source_product = product(chosen["product_id"])
            active_destinations = [p for p in list_pages(enabled_only=True)]
            if chosen.get("media_type") != "video" or not str(chosen.get("media_path") or "").lower().endswith(".mp4"):
                active_destinations = [p for p in active_destinations if p["platform"] != "YouTube"]
            st.caption("O mesmo conteúdo pode ser enviado a páginas de nichos diferentes. O nicho não bloqueia a distribuição.")
            selected_destinations = st.multiselect(
                "Destinos que receberão este conteúdo",
                active_destinations,
                default=active_destinations,
                format_func=lambda p: f'{PLATFORM_ICONS.get(p["platform"], "🌐")} {p["platform"]} · {p["niche"]} — {p["name"]}',
                key="all_active_distribution_destinations",
            )
            if selected_destinations:
                st.markdown(f"**{len(selected_destinations)} destino(s) selecionado(s)**")
                st.warning("A distribuição cria itens nas filas individuais; não confirma publicação nas plataformas.")
                if st.button("Adicionar às filas individuais", type="primary", use_container_width=True):
                    try:
                        ids = enqueue_for_pages(source_product, chosen, page_ids=[p["id"] for p in selected_destinations])
                        st.success(f"{len(ids)} publicação(ões) adicionada(s) às filas individuais.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Não foi possível distribuir: {exc}")
            else:
                st.info("Não há destinos selecionados. Ative ou selecione ao menos uma página/canal.")
        else:
            st.info("Ainda não há publicações cadastradas para distribuir.")

    # ---------------------------------------------------------------------
    # Aba: fila individual do destino selecionado
    # ---------------------------------------------------------------------
    with tab_queue:
        st.subheader("Fila de publicações")
        st.caption(f'{platform} · {selected["niche"]} · {selected["name"]}')

        queue = page_queue(selected_id)
        if not queue:
            st.info("Ainda não há publicações distribuídas para este destino.")
        else:
            st.metric("Itens nesta fila", len(queue))
            for item in queue:
                with st.container(border=True):
                    left, right = st.columns([4, 1])
                    left.markdown(f'**{item["product_title"]}**')
                    left.caption(
                        f'Fila #{item["id"]} · {item["platform"]} · {item["niche"]}'
                    )
                    right.write(item["status"])
                    if item.get("error"):
                        st.error(item["error"])

    st.caption(
        "Observação: esta seção gerencia os 15 destinos, integrações e filas individuais. "
        "A distribuição não executa, por si só, o envio remoto às plataformas."
    )
