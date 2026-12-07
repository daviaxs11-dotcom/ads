import json

def director_prompt(product, duration, format_name, constraints):
    data = {"produto": product["name"], "descricao": product["description"],
            "preco": product["price"], "duracao": duration, "formato": format_name,
            "restricoes": constraints}
    return f"""Crie um anúncio comercial objetivo. Você decide automaticamente nicho, público-alvo, conceito visual e cores.
Use os dados reais, não invente características. Preserve aparência e marca do produto.
Responda somente JSON válido e curto, sem explicações longas, com EXATAMENTE esta estrutura:
{{
 "product_niche":"nicho",
 "target_audience":"público em poucas palavras",
 "creative_concept":"conceito em uma frase",
 "visual_direction":"estilo visual em uma frase",
 "color_palette":["#112233","#FFFFFF"],
 "call_to_action":"chamada curta",
 "total_duration_seconds":{duration},
 "scenes":[
  {{"duration_seconds":{max(1, duration//3)},"purpose":"abertura", "visual_description":"instrução visual simples", "on_screen_text":"texto curto"}},
  {{"duration_seconds":{max(1, duration//3)},"purpose":"apresentar o produto", "visual_description":"instrução visual simples", "on_screen_text":"benefício confirmado"}},
  {{"duration_seconds":{max(1, duration-2*(duration//3))},"purpose":"encerrar e vender", "visual_description":"instrução visual simples", "on_screen_text":"preço e chamada"}}
 ],
 "social_caption":"legenda curta"
}}
Ajuste a soma das durações das 3 cenas para {duration} segundos. Textos breves. Não inclua hashtags, locução, música, justificativas nem campos extras.
DADOS: {json.dumps(data, ensure_ascii=False)}
""".strip()
