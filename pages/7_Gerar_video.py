import json
from pathlib import Path

import streamlit as st

from modules.db import (
    init_db, products, product, add_publication, query,
)
from modules.images import split_images
from modules.video_generator import generate_product_video
from modules.music_library import select_music
from modules.video_templates import list_templates, recommend_template
from modules.music_recommender import recommend_music
from modules.copywriter import generate_platform_captions
from modules.approval import send_for_approval
from modules.ui import sidebar
from modules.theme import page_header

VIDEO_CHANNELS = [
    "Facebook",
    "Instagram",
    "YouTube",
]

CAPTION_SOURCE = {
    "Facebook": "Facebook",
    "Instagram": "Instagram",
    "YouTube": "YouTube",
}

st.set_page_config(
    page_title="Gerar vídeo promocional",
    page_icon="🎬",
    layout="wide",
)

init_db()
sidebar()

page_header(
    "Vídeos <em>promocionais</em>",
    "Crie vídeos, receba recomendações musicais e envie cada canal para aprovação.",
    kicker="Criação",
)

ps = products()

if not ps:
    st.info("Cadastre um produto primeiro.")
    st.stop()

opts = {
    f"#{item['id']} · {item['title']}": item["id"]
    for item in ps
}

selected = st.selectbox("Produto", list(opts))
p = product(opts[selected])

if not p:
    st.error("Não foi possível carregar o produto selecionado.")
    st.stop()

photos = [
    Path(path).expanduser()
    for path in split_images(p.get("images"))
    if Path(path).expanduser().is_file()
]

left, right = st.columns(2)

with left:
    st.subheader("Dados do produto")
    st.markdown(f"**{p.get('title') or 'Produto'}**")
    st.write(p.get("description") or "Sem descrição cadastrada.")
    st.caption(f"Preço: {p.get('price') or 'Não informado'}")
    st.caption(f"Fotos disponíveis: {len(photos)}")

with right:
    st.subheader("Fotos utilizadas")
    if photos:
        st.image(str(photos[0]), caption="Primeira foto", use_container_width=True)
        if len(photos) > 1:
            with st.expander(f"Ver outras {len(photos) - 1} fotos"):
                for photo in photos[1:]:
                    st.image(str(photo), use_container_width=True)
    else:
        st.warning("Este produto não possui fotos válidas.")

st.divider()
st.subheader("Modelos de anúncios")

templates = list_templates()
labels = {key: value["name"] for key, value in templates.items()}

template_key = f"video_template_{p['id']}"
reason_key = f"video_template_reason_{p['id']}"

if (
    template_key not in st.session_state
    or st.session_state[template_key] not in templates
):
    st.session_state[template_key] = "editorial"

goal = st.selectbox(
    "Objetivo do anúncio",
    ["Venda", "Lançamento", "Promoção", "Divulgação da coleção"],
    key=f"video_goal_{p['id']}",
)

style = st.selectbox(
    "Estilo desejado",
    [
        "Automático",
        "Elegante",
        "Moderno",
        "Minimalista",
        "Chamativo",
        "Jovem e dinâmico",
    ],
    key=f"video_style_{p['id']}",
)

if st.button("✨ Escolher modelo com IA", use_container_width=True):
    try:
        with st.spinner("Analisando somente os dados textuais..."):
            recommendation = recommend_template(
                p, goal=goal, style=style
            )

        st.session_state[template_key] = recommendation["template_id"]
        st.session_state[reason_key] = recommendation["reason"]
        st.success(
            "Modelo recomendado: " + labels[recommendation["template_id"]]
        )
    except Exception as exc:
        st.error(f"Não foi possível escolher o modelo: {exc}")

selected_template = st.selectbox(
    "Modelo visual do anúncio",
    options=list(templates.keys()),
    format_func=lambda key: labels[key],
    key=template_key,
)

st.caption(templates[selected_template]["description"])

if st.session_state.get(reason_key):
    st.info("Justificativa da IA: " + st.session_state[reason_key])

st.caption(
    "A IA recebe somente dados textuais. Fotos e renderização permanecem locais."
)

st.divider()
st.subheader("Configurar vídeo")

duration = st.slider(
    "Duração do vídeo (segundos)",
    min_value=15,
    max_value=30,
    value=20,
    key=f"video_duration_{p['id']}",
)

caption = st.text_area(
    "Texto promocional exibido no vídeo",
    value=(
        p.get("description")
        or f"Confira {p.get('title') or 'este produto'} na KedaStore!"
    ),
    height=110,
    key=f"video_caption_{p['id']}",
)

st.divider()
st.subheader("Destinos da campanha")

selected_channels = st.multiselect(
    "Onde deseja preparar este vídeo?",
    VIDEO_CHANNELS,
    default=VIDEO_CHANNELS,
    key=f"video_channels_{p['id']}",
)

st.caption(
    "Cada destino receberá uma aprovação individual pelo WhatsApp."
)

music_key = f"video_music_recommendations_{p['id']}"

if st.button(
    "🎵 Recomendar música com IA",
    use_container_width=True,
    disabled=not selected_channels,
):
    try:
        with st.spinner("Recomendando trilhas para cada plataforma..."):
            recs = recommend_music(
                p,
                duration=duration,
                goal=goal,
            )
        st.session_state[music_key] = recs
        st.success("Recomendações musicais criadas.")
    except Exception as exc:
        st.error(f"Erro ao recomendar música: {exc}")

recommendations = st.session_state.get(music_key)

if recommendations:
    st.subheader("Recomendações musicais por destino")

    for channel in selected_channels:
        rec = recommendations.get(channel)
        if not rec:
            continue

        with st.expander(f"🎵 {channel}", expanded=True):
            st.write(f"**Gênero:** {rec['genre']}")
            st.write(f"**Clima:** {rec['mood']}")
            st.write(f"**Ritmo:** {rec['bpm']}")
            st.write(f"**Instrumentos:** {rec['instruments']}")
            st.write(f"**Termos de busca:** {rec['search_terms']}")
            st.caption(f"Biblioteca: {rec['library']}")
            st.caption(rec["license_note"])

    st.info(
        "Ao gerar o vídeo, o sistema selecionará automaticamente uma "
        "faixa da biblioteca local e incorporará o áudio ao MP4."
    )

    st.markdown(
        "[Meta Sound Collection](https://www.facebook.com/sound/collection/) · "
        "[TikTok Commercial Music Library](https://ads.tiktok.com/business/creativecenter/music/pc/en) · "
        "[YouTube Audio Library](https://www.youtube.com/audiolibrary/music)"
    )

st.divider()

if st.button(
    "🎬 Gerar vídeo",
    type="primary",
    use_container_width=True,
    disabled=not photos,
):
    try:
        recs = st.session_state.get(music_key)
        if not recs:
            with st.spinner("A IA está recomendando o estilo musical..."):
                recs = recommend_music(p, duration=duration, goal=goal)
                st.session_state[music_key] = recs

        music = select_music(recs, selected_channels or VIDEO_CHANNELS)

        with st.spinner(f"Gerando vídeo e incorporando {music['name']}..."):
            output = generate_product_video(
                product=p,
                caption=caption,
                duration=duration,
                template_id=selected_template,
                music_path=music["path"],
            )

        output_path = Path(output).resolve()
        videos_dir = (Path.cwd() / "data" / "videos").resolve()

        if videos_dir not in output_path.parents or not output_path.is_file():
            raise RuntimeError("O gerador retornou um arquivo fora da pasta de vídeos.")

        st.session_state["generated_product_video"] = {
            "product_id": p["id"],
            "path": str(output_path),
            "duration": duration,
            "template": selected_template,
            "caption": caption,
            "music_name": music["name"],
            "music_path": music["path"],
        }
        st.success(f"Vídeo gerado com a música: {music['name']}")

    except Exception as exc:
        st.error(f"Não foi possível gerar o vídeo: {exc}")

generated = st.session_state.get("generated_product_video")

if generated and generated.get("product_id") == p["id"]:
    video_path = Path(generated["path"]).expanduser()

    if not video_path.is_file():
        st.warning("Arquivo de vídeo não encontrado. Gere novamente.")
        st.stop()

    st.divider()
    st.subheader("Prévia do vídeo")
    st.video(str(video_path))

    st.caption(
        f"Duração: {generated['duration']} segundos · "
        f"Modelo: {labels.get(generated['template'], generated['template'])}"
    )
    if generated.get("music_name"):
        st.caption(f"🎵 Música incorporada: {generated['music_name']}")

    st.download_button(
        "⬇️ Baixar vídeo MP4",
        data=video_path.read_bytes(),
        file_name=f"kedastore_produto_{p['id']}.mp4",
        mime="video/mp4",
        use_container_width=True,
    )

    st.divider()
    st.subheader("Enviar para aprovação")

    ready = bool(
        selected_channels
        and recommendations
        and all(channel in recommendations for channel in selected_channels)
    )

    if not recommendations:
        st.info("Gere primeiro as recomendações musicais.")
    elif not selected_channels:
        st.info("Selecione pelo menos um destino.")

    if st.button(
        "📲 Enviar vídeo para aprovação no WhatsApp",
        type="primary",
        use_container_width=True,
        disabled=not ready,
    ):
        results = []
        success_count = 0

        try:
            with st.spinner("Gerando os textos específicos de cada plataforma..."):
                captions = generate_platform_captions(p)
        except Exception as exc:
            st.error(f"Não foi possível gerar os textos: {exc}")
            captions = None

        if captions:
            music_json = json.dumps(
                recommendations,
                ensure_ascii=False,
            )
            resolved_video = str(video_path.resolve())

            for channel in selected_channels:
                previous = query(
                    """
                    SELECT id, status
                    FROM publications
                    WHERE media_path=? AND channel=?
                      AND status IN (
                        'Aguardando aprovação', 'Aprovado',
                        'Publicando', 'Publicado'
                      )
                    ORDER BY id DESC LIMIT 1
                    """,
                    (resolved_video, channel),
                )

                if previous:
                    results.append(
                        f"ℹ️ {channel}: publicação #{previous[0]['id']} "
                        f"já existe ({previous[0]['status']})."
                    )
                    continue

                pub_id = add_publication(
                    p["id"],
                    channel,
                    captions[CAPTION_SOURCE[channel]],
                    media_path=resolved_video,
                    media_type="video",
                    music_recommendation=music_json,
                )

                ok, message = send_for_approval(pub_id)

                results.append(
                    ("✅ " if ok else "⚠️ ") + f"{channel}: {message}"
                )

                if ok:
                    success_count += 1

        st.session_state[
            f"video_approval_result_{p['id']}_{video_path.name}"
        ] = results

        if success_count:
            st.success(
                f"{success_count} destino(s) enviado(s) para aprovação."
            )

    result_key = f"video_approval_result_{p['id']}_{video_path.name}"

    for result in st.session_state.get(result_key, []):
        st.write(result)

    st.info(
        "A publicação permanece bloqueada até você responder "
        "APROVAR com o ID recebido pelo WhatsApp."
    )
else:
    st.info("Escolha um modelo, configure o vídeo e clique em Gerar vídeo.")
