"""Cenário com superfície de apoio que combina com o tipo de produto (videogame na estante, chaleira na mesa).

O prompt descreve só o ambiente e a superfície VAZIA, nunca o produto: a foto real é colocada por cima.
"""
import re
import unicodedata

# (palavras do título, cenários possíveis). Acrescente linhas para novos tipos de produto.
APOIOS = (
    ("chaleira cafeteira liquidificador batedeira panela airfryer fritadeira torradeira sanduicheira garrafa",
     ("wooden kitchen table top, blurred bright kitchen behind", "white marble kitchen counter, blurred cabinets behind")),
    ("videogame console playstation xbox nintendo controle",
     ("wooden media shelf, blurred living room with soft ambient lights behind",
      "dark entertainment center shelf, blurred gaming room with purple glow behind")),
    ("perfume colonia hidratante shampoo sabonete maquiagem",
     ("marble bathroom counter, blurred elegant bathroom behind", "wooden vanity top, blurred bedroom with window light behind")),
    ("caixa soundbar fone relogio notebook monitor teclado mouse roteador camera",
     ("clean wooden desk top, blurred modern home office behind", "matte black shelf, blurred living room behind")),
    ("furadeira parafusadeira ferramenta serra lixadeira martelo",
     ("worn wooden workbench top, blurred workshop behind",)),
    ("whey creatina suplemento",
     ("dark stone counter, blurred gym behind", "wooden kitchen counter, blurred morning kitchen behind")),
    ("tenis sapato sandalia bota chinelo",
     ("polished concrete floor, blurred city street behind", "light wooden floor, blurred modern bedroom behind")),
)
_ACESSORIOS = {"capa", "capinha", "suporte", "pelicula", "adesivo"}


def cenarios_de_apoio(titulo: str) -> tuple[str, ...]:
    """Cenários para o produto, ou () quando o tipo não é reconhecido (usa o cenário comum)."""
    texto = unicodedata.normalize("NFKD", str(titulo)).encode("ascii", "ignore").decode().lower()
    palavras = re.findall(r"[a-z0-9]+", texto)[:4]
    if palavras and palavras[0] in _ACESSORIOS:
        return ()
    for palavra in palavras:                        # a primeira palavra reconhecida manda
        for chaves, cenas in APOIOS:
            if palavra in chaves.split() or palavra.rstrip("s") in chaves.split():
                return cenas
    return ()


def prompt_apoio(cena: str, formato_largo: bool = False) -> str:
    return (f"{cena}, the empty flat surface fills the bottom third of the frame, eye level straight view, "
            "shallow depth of field, soft natural light, realistic commercial photography of an empty scene, "
            + ("wide composition" if formato_largo else "vertical composition"))
