from pathlib import Path
import ast

path = Path('modules/whatsapp_intake.py')
source = path.read_text(encoding='utf-8')


def replace_function(text, name, replacement):
    marker = f'def {name}('
    start = text.find(marker)
    if start < 0:
        raise RuntimeError(f'Não encontrei {name} em {path}.')
    next_def = text.find('\ndef ', start + len(marker))
    if next_def < 0:
        raise RuntimeError(f'Não encontrei o fim da função {name}.')
    return text[:start] + replacement.rstrip() + '\n\n' + text[next_def + 1:]


ask_function = r'''def _ask_coupon_redeem(chat_id, data):
    """Pergunta primeiro se existe código; código digitável é opcional."""
    from modules.coupon_ads import discount_label
    lines = []
    if data.get('external_id'):
        lines.append(f"• ID externo: {data['external_id']}")
    lines.append(f"• Benefício: {discount_label(data)}")
    if data.get('valid_until'):
        lines.append('• Validade: até ' + datetime.fromisoformat(data['valid_until']).strftime('%d/%m/%Y'))
    if data.get('min_purchase'):
        lines.append('• Compra mínima: R$ ' + f"{data['min_purchase']:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.'))
    if data.get('conditions'):
        lines.append('• Condições: ' + data['conditions'])
    _send(chat_id,
          '📩 Entendi os dados do cupom:\n' + '\n'.join(lines) +
          '\n\nEsse cupom possui um código que o cliente precisa digitar?'
          '\nResponda SIM ou NÃO.\n\n(Envie CANCELAR para descartar.)')
'''

finish_function = r'''def _finish_pending_coupon(chat_id, body):
    """Conduz a escolha código SIM/NÃO e conclui o cadastro do cupom."""
    data = _pending_coupon_get(chat_id)
    if not data:
        return False

    text = (body or '').strip()
    normalized = unicodedata.normalize('NFKD', text.lower()).encode('ascii', 'ignore').decode('ascii')
    normalized = re.sub(r'[^a-z0-9 ]', '', normalized).strip()

    if normalized in ('cancelar', 'cancela', 'parar'):
        _pending_coupon_set(chat_id, None)
        _send(chat_id, 'Cadastro do cupom cancelado.')
        return True

    stage = data.get('_stage', 'choice')

    if stage == 'choice':
        if normalized in ('sim', 's', 'tem', 'possui', 'com codigo', 'com'):
            data['_stage'] = 'code'
            _pending_coupon_set(chat_id, data)
            _send(chat_id, 'Certo! Envie o código digitável do cupom.\nExemplo: KEDA10\n\n(Envie CANCELAR para descartar.)')
            return True
        if normalized in ('nao', 'n', 'nao tem', 'sem codigo', 'nao possui', 'sem'):
            data['_stage'] = 'redeem'
            _pending_coupon_set(chat_id, data)
            missing = []
            if not data.get('external_id'):
                missing.append('ID: 13774391')
            if not data.get('redemption_url'):
                missing.append('Link: https://...')
            if not missing:
                try:
                    cid = save_coupon(data)
                    _pending_coupon_set(chat_id, None)
                    _send(chat_id, _coupon_saved_message(data, cid))
                except Exception as exc:
                    _send(chat_id, f'Não consegui concluir o cupom: {exc}')
                return True
            _send(chat_id,
                  'Tudo bem, vamos cadastrar sem código digitável. O cliente fará o resgate pelo link. '
                  'Envie os dados abaixo (o ID é apenas identificador, não é código):\n' +
                  '\n'.join(missing) + '\n\n(Envie CANCELAR para descartar.)')
            return True
        _send(chat_id, 'Por favor, responda SIM se existe código digitável ou NÃO se o cupom é resgatado sem código.')
        return True

    if stage == 'code':
        code_match = re.match(r'(?is)^\s*(?:c[oó]digo\s*[:\-]?\s*)?([A-Za-z0-9][A-Za-z0-9_-]{2,19})\s*$', text)
        if not code_match:
            _send(chat_id, 'Não consegui identificar o código. Envie somente o código (de 3 a 20 caracteres), por exemplo: KEDA10.')
            return True
        code = code_match.group(1).upper()
        if not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]{2,19}', code):
            _send(chat_id, 'O código deve ter de 3 a 20 caracteres: letras, números, hífen ou sublinhado.')
            return True
        data['code'] = code
        data.pop('_stage', None)
        try:
            cid = save_coupon(data)
            _pending_coupon_set(chat_id, None)
            _send(chat_id, _coupon_saved_message(data, cid))
        except Exception as exc:
            data['_stage'] = 'code'
            _pending_coupon_set(chat_id, data)
            _send(chat_id, f'Não consegui concluir o cupom: {exc}\nEnvie o código novamente ou CANCELAR.')
        return True

    if stage == 'redeem':
        id_match = re.search(r'(?im)^\s*(?:id(?:\s+externo)?|identificador)\s*[:\-]?\s*(\d+)\s*$', text)
        link_match = re.search(r'(?im)^\s*(?:link|url)(?:\s+de\s+resgate)?\s*[:\-]?\s*(https?://\S+)\s*$', text)
        # Também aceita um link enviado sozinho.
        if not link_match and re.fullmatch(r'https?://\S+', text, re.I):
            link_match = re.match(r'(.+)', text)
        if id_match:
            data['external_id'] = id_match.group(1)
        if link_match:
            url = link_match.group(1).rstrip('.,);]')
            parsed = urlparse(url)
            if parsed.scheme not in ('http', 'https') or not parsed.netloc:
                _send(chat_id, 'O link precisa começar com https:// ou http://. Envie novamente.')
                return True
            data['redemption_url'] = url
        if not id_match and not link_match:
            _send(chat_id, 'Envie os dados sem código neste formato:\nID: 13774391\nLink: https://...\nO ID não é um código digitável.')
            return True
        missing = []
        if not data.get('external_id'):
            missing.append('ID: 13774391')
        if not data.get('redemption_url'):
            missing.append('Link: https://...')
        if missing:
            _pending_coupon_set(chat_id, data)
            _send(chat_id, 'Recebi parte dos dados. Ainda falta:\n' + '\n'.join(missing))
            return True
        data.pop('_stage', None)
        try:
            cid = save_coupon(data)
            _pending_coupon_set(chat_id, None)
            _send(chat_id, _coupon_saved_message(data, cid))
        except Exception as exc:
            data['_stage'] = 'redeem'
            _pending_coupon_set(chat_id, data)
            _send(chat_id, f'Não consegui concluir o cupom: {exc}\nConfira o ID e o link e envie novamente.')
        return True

    # Compatibilidade com um cadastro pendente criado antes desta atualização.
    data['_stage'] = 'choice'
    _pending_coupon_set(chat_id, data)
    _send(chat_id, 'Esse cupom possui um código que o cliente precisa digitar? Responda SIM ou NÃO.')
    return True
'''

source = replace_function(source, '_ask_coupon_redeem', ask_function)
source = replace_function(source, '_finish_pending_coupon', finish_function)

# Marca explicitamente a etapa de escolha quando o parser detecta cupom sem forma de resgate.
old = '''    try:\n        data = _coupon_fields(body)\n        cid = save_coupon(data)\n        _pending_coupon_set(chat_id, None)\n        _send(chat_id, _coupon_saved_message(data, cid))\n    except _CouponNeedsRedeem as need:\n        _pending_coupon_set(chat_id, need.partial)\n        _ask_coupon_redeem(chat_id, need.partial)'''
new = '''    try:\n        data = _coupon_fields(body)\n        if not data.get('code'):\n            data['_stage'] = 'choice'\n            _pending_coupon_set(chat_id, data)\n            _ask_coupon_redeem(chat_id, data)\n        else:\n            cid = save_coupon(data)\n            _pending_coupon_set(chat_id, None)\n            _send(chat_id, _coupon_saved_message(data, cid))\n    except _CouponNeedsRedeem as need:\n        need.partial['_stage'] = 'choice'\n        _pending_coupon_set(chat_id, need.partial)\n        _ask_coupon_redeem(chat_id, need.partial)'''
if source.count(old) != 1:
    raise RuntimeError('Não encontrei exatamente o bloco de início do cadastro pendente de cupom.')
source = source.replace(old, new, 1)

# Valida sintaxe antes de gravar.
ast.parse(source)
path.write_text(source, encoding='utf-8')
print('OK: fluxo de cupom atualizado em modules/whatsapp_intake.py')
print('OK: código digitável opcional; WhatsApp pergunta SIM/NÃO e, sem código, solicita ID + link.')
