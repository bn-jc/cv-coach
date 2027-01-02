"""Who runs Lena and how to reach a person: used by the terms, the privacy
page, the landing page footer and the chat's 'termos' / 'contacto' command.

Set in Coolify (nothing personal lives in the code):

  LEGAL_NAME        who runs the service, as it should appear in the terms
                    (a person's name or a company, optionally with NUIT)
  CONTACT_WHATSAPP  a number people can message, e.g. 84 123 4567
  CONTACT_EMAIL     an email address

Until they are set the pages say "a definir".
"""
import html
import os
import re

import payments

NAME = (os.getenv("LEGAL_NAME") or "").strip()
WHATSAPP = (os.getenv("CONTACT_WHATSAPP") or "").strip()
EMAIL = (os.getenv("CONTACT_EMAIL") or "").strip()
UNSET = "a definir"
REFUND_DAYS = 7
UPDATED = "2 de Janeiro de 2027"


def operator():
    return NAME or UNSET


def wa_link(number):
    """https://wa.me/258841234567 from '84 123 4567' or '+258 84 123 4567'."""
    digits = re.sub(r"\D", "", number)
    if len(digits) == 9 and digits.startswith("8"):
        digits = "258" + digits
    return f"https://wa.me/{digits}" if len(digits) >= 11 else ""


def contact_html():
    """'WhatsApp 84 123 4567 · ana@x.mz' as links, or 'a definir'."""
    parts = []
    if WHATSAPP:
        link = wa_link(WHATSAPP)
        label = f"WhatsApp {html.escape(WHATSAPP)}"
        parts.append(f'<a href="{link}" rel="noopener">{label}</a>' if link else label)
    if EMAIL:
        parts.append(f'<a href="mailto:{html.escape(EMAIL)}">{html.escape(EMAIL)}</a>')
    return " · ".join(parts) or UNSET


def contact_text():
    """For the chat (WhatsApp and web): plain text."""
    parts = []
    if WHATSAPP:
        parts.append(f"WhatsApp {WHATSAPP}")
    if EMAIL:
        parts.append(EMAIL)
    return " ou ".join(parts)


def refund_rule():
    return (f"Se pagou e a {_agent()} não conseguir entregar o que comprou (por exemplo, os ficheiros "
            f"não são criados), ou se o mesmo pagamento foi confirmado duas vezes, devolvemos o valor "
            f"por inteiro. Peça o reembolso até {REFUND_DAYS} dias depois do pagamento, com a referência "
            f"LENA-.")


def _agent():
    import brand
    return brand.AGENT


def chat_summary():
    """Short reply to 'termos', 'reembolso' or 'contacto' in the chat."""
    who = contact_text()
    lines = [refund_rule()]
    if who:
        lines.append(f"Fale com uma pessoa: {who}.")
    lines.append("Os termos e a política de privacidade completos estão no site, em /termos e /privacidade.")
    return "\n".join(lines)


def pay_methods():
    ways = [w for w, on in (("M-Pesa", payments.MPESA), ("e-Mola", payments.EMOLA)) if on]
    return " ou ".join(ways)


# ---------- the pages ----------

def _s(title, *paras):
    body = "".join(p if p.startswith("<") else f"<p>{p}</p>" for p in paras)
    return f"<section><h2>{title}</h2>{body}</section>"


def _ul(*items):
    return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"


def terms_body(agent, article):
    a, A = article, article.upper()
    who, contact = html.escape(operator()), contact_html()
    if payments.enabled():
        prices = _s(
            "5. Preços e pagamento",
            f"Criar o CV no chat, vê-lo completo, pedir mudanças e comparar com vagas é grátis. "
            f"O pacote (CV em Word e PDF, carta de apresentação e treino de entrevista) custa "
            f"<b>{payments.PRICE_MT} MT</b>. O modo Smart custa <b>{payments.SMART_PRICE_MT} MT</b> e inclui o "
            f"pacote; quem já tem o pacote paga só a diferença "
            f"(<b>{payments.price(payments.SMART, True)} MT</b>). Cada pagamento é único, sem subscrição.",
            f"Paga por {pay_methods()}, do seu telemóvel, com a referência LENA- que {a} {agent} lhe dá, e envia "
            f"no chat o código da transação que vem no SMS. Confirmamos cada pagamento à mão; o acesso abre na "
            f"mensagem seguinte depois da confirmação. Se o código não puder ser confirmado, dizemos-lhe no chat.",
            "O acesso pago fica ligado a esta conversa (este navegador, ou este número de WhatsApp). Se mudar de "
            "telemóvel ou limpar o navegador, contacte-nos com a sua referência.")
    else:
        prices = _s("5. Preços e pagamento",
                    "Durante o piloto, o serviço é gratuito. Se passar a haver pagamentos, os preços aparecem no "
                    "site e no chat antes de pagar, e estes termos são actualizados.")
    return "".join([
        _s("1. Quem somos",
           f"{A} {agent} é um serviço que ajuda a criar e melhorar o CV, gerido por <b>{who}</b>. "
           f"Contacto: {contact}."),
        _s("2. O que " + a + " " + agent + " faz",
           f"{A} {agent} faz-lhe perguntas e escreve um CV com as suas respostas, compara o CV com anúncios de "
           "vagas que cola no chat, sugere cursos, escreve cartas de apresentação e faz treinos de entrevista. "
           "Para isso usa inteligência artificial (IA)."),
        _s("3. A sua parte",
           _ul("Dê informação verdadeira sobre si. Não use o serviço para fazer o CV de outra pessoa sem a "
               "autorização dela.",
               f"Leia o CV e a carta antes de os enviar. {A} {agent} não inventa factos de propósito, mas a IA "
               "pode errar; o que envia a um empregador é da sua responsabilidade.",
               "Não tente abusar do serviço (por exemplo, envio automático de mensagens em massa).")),
        _s("4. O que não prometemos",
           f"{A} {agent} não garante entrevistas nem emprego. A comparação com vagas e os cursos sugeridos são "
           "conselhos. Os cursos e sites de terceiros não são nossos: preços, datas e vagas podem mudar."),
        prices,
        _s("6. Reembolsos",
           refund_rule(),
           f"Para pedir, contacte-nos ({contact}) com a referência e o código da transação. Devolvemos pelo "
           "mesmo meio de pagamento."),
        _s("7. Menores de idade",
           f"Se tem menos de 18 anos, use {a} {agent} com o conhecimento do seu encarregado de educação, "
           "sobretudo antes de pagar."),
        _s("8. Mudanças no serviço e nos termos",
           "Estamos em piloto: o serviço pode mudar ou parar. Se deixarmos de oferecer algo que pagou e ainda "
           "não pôde usar, devolvemos o valor. Quando mudarmos estes termos, a data no topo muda; o que já "
           "comprou continua com as condições do dia da compra."),
        _s("9. Lei aplicável",
           "Estes termos seguem a lei da República de Moçambique. Se houver um problema, fale connosco primeiro; "
           "se não resolvermos, pode recorrer às entidades de defesa do consumidor e aos tribunais "
           "moçambicanos."),
        _s("10. Privacidade", 'Como tratamos os seus dados está na <a href="/privacidade">política de privacidade</a>.'),
    ])


def privacy_body(agent, article, retention_days, backup_days):
    a, A = article, article.upper()
    who, contact = html.escape(operator()), contact_html()
    keep = (f"Apagamos a sua conversa e o seu CV depois de <b>{retention_days} dias sem uso</b>."
            if retention_days > 0 else "Guardamos a sua conversa e o seu CV até os apagar.")
    backups = (f" As cópias de segurança diárias guardam-se {backup_days} dias, por isso uma cópia do que "
               f"apagou pode durar até {backup_days} dias nelas." if backup_days > 0 else "")
    return "".join([
        _s("Quem é responsável", f"<b>{who}</b>. Contacto: {contact}."),
        _s("O que guardamos",
           _ul("O que escreve para o CV: nome, contacto, formação, experiência, competências, línguas, e o CV "
               "que resulta. Também os anúncios de vagas que cola e as respostas do treino de entrevista.",
               "No site: um número aleatório num cookie, para a conversa continuar. Não pedimos registo, email "
               "nem senha.",
               "No WhatsApp: o seu número fica guardado só como um código irreversível (hash), não em claro.",
               "Pagamentos: referência, código da transação, valor, plano, estado e datas.",
               "Contagens de uso (por exemplo, quantos CV foram feitos) e custos da IA, sem o conteúdo das "
               "mensagens.")),
        _s("O que não pedimos",
           f"{A} {agent} não pede idade, estado civil, religião, documento de identificação nem morada. Não os "
           "escreva se não quiser que apareçam no CV."),
        _s("Para quê",
           _ul("Fazer, melhorar e entregar o seu CV, a carta e o treino de entrevista.",
               "Confirmar pagamentos e tratar reembolsos.",
               "Perceber o que funciona, com contagens sem conteúdo, e travar abusos (o endereço IP é usado "
               "só em memória, para limitar o número de mensagens).")),
        _s("Com quem partilhamos",
           _ul("<b>Anthropic</b> (Estados Unidos), que fornece a IA: recebe o texto necessário para cada passo, "
               "como as suas respostas, o CV ou o anúncio. Segundo as condições comerciais da Anthropic, esses "
               "dados não são usados para treinar os modelos.",
               "<b>Meta</b>, se usar o WhatsApp: as mensagens passam pelo WhatsApp.",
               "O fornecedor do servidor onde o serviço corre."),
           "Não vendemos os seus dados e não mostramos publicidade."),
        _s("Quanto tempo",
           keep + backups,
           "Os ficheiros Word e PDF ficam disponíveis para descarregar 15 minutos e não são guardados. Os "
           "registos de pagamento ficam para as contas, sem ligação a si depois de apagar os seus dados."),
        _s("Os seus direitos",
           _ul("Ver e corrigir: escreva <b>editar</b> no chat para ver e mudar o CV.",
               f"Apagar: escreva <b>apagar os meus dados</b> no chat e apagamos logo a conversa e o CV.{backups}",
               f"Perguntar ou reclamar: {contact}.")),
        _s("Cookies",
           "Usamos um único cookie, necessário para a conversa continuar (dura até 90 dias). Não usamos cookies "
           "de publicidade nem de estatísticas. O histórico visível da conversa fica também no próprio "
           "navegador, só enquanto o separador estiver aberto."),
        _s("Segurança",
           "A ligação é cifrada (https), o cookie é assinado e o painel de gestão exige uma chave."),
        _s("Menores de idade",
           f"Se tem menos de 18 anos, use {a} {agent} com o conhecimento do seu encarregado de educação."),
        _s("Mudanças",
           "Quando mudarmos esta política, a data no topo muda. Os termos de uso estão em "
           '<a href="/termos">termos e condições</a>.'),
    ])


def footer_html():
    return ('<footer class="foot"><p>__BRAND__ · Moçambique · '
            '<a href="/termos">Termos</a> · <a href="/privacidade">Privacidade</a></p>'
            f'<p>Contacto: {contact_html()}</p></footer>')
