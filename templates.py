"""Ready-made CVs for practical jobs (pedreiro, motorista, empregada doméstica…).

Each template has the typical tasks and skills of the job already written, so
Lena only asks the personal part: name, contact, where and how long they
worked, then a tick list of the tasks. Nothing goes into the CV unless the
person ticks it: a template is a list of questions, not a list of claims.

Per template:
- name: as shown in the list, both forms ("Pedreiro(a)"); m / f: each form, used
  when the person typed one ("sou pedreira") and given to the AI.
- own_ex: the example of a task of their own ("1 3, faço pavês e passeios").
- words: other ways people write it, matched after norm() (no accents, lower case).
- items: up to 9 tasks and skills to tick (the tick reply takes the digits 1-9).
- work_ex: the example under "Onde trabalhou…?".
- cert_ex: the example under "Tem algum curso ou certificado?".
- extras: questions only this job needs: (key, label, question, choices). The
  AI and the preview get "<label>: <choice>" ("Carta de condução: Categoria B").
"""
import re

from textmatch import norm

SCHOOLING = ["Até à 7ª classe", "10ª classe", "12ª classe", "Curso técnico / médio", "Ensino superior"]
CERTS = ["Carta de condução", "Curso no INEFP", "Curso profissional", "Primeiros socorros",
         "Curso de informática", "Higiene e segurança no trabalho"]
# Asked of every practical job: what employers in these jobs look for first.
QUALITIES = ["Pontualidade", "Responsabilidade", "Honestidade", "Boa apresentação", "Respeito pelas regras",
             "Trabalho em equipa", "Calma sob pressão", "Vontade de aprender", "Cuidado com o material"]
AVAILABILITY = ["Imediata", "Tempo inteiro", "Part-time", "Turnos", "Fins-de-semana", "Noites", "Viagens",
                "Mudar de cidade"]
LANGUAGES = ["Português", "Inglês", "Changana", "Ronga", "Emakhuwa", "Sena", "Ndau", "Chuwabo"]

TEMPLATES = {
    "pedreiro": {
        "name": "Pedreiro(a)", "m": "Pedreiro", "f": "Pedreira",
        "own_ex": "faço pavês e passeios",
        "words": ["pedreiro", "pedreira", "construcao civil", "obras"],
        "items": ["Assentar blocos e tijolos", "Fazer reboco e acabamentos", "Preparar argamassa e betão",
                  "Fazer fundações, pilares e lajes", "Colocar mosaico e azulejo", "Ler medidas e plantas simples",
                  "Trabalhar em andaimes com segurança", "Fazer reparações e remodelações"],
        "work_ex": "Construtora Teixeira, 2019-2024; obras por conta própria, 2016-2019",
        "cert_ex": "curso de construção civil no INEFP, 2018",
        "extras": [],
    },
    "carpinteiro": {
        "name": "Carpinteiro(a)", "m": "Carpinteiro", "f": "Carpinteira",
        "own_ex": "faço camas e beliches",
        "words": ["carpinteiro", "carpinteira", "marceneiro", "carpintaria"],
        "items": ["Fazer portas, janelas e aros", "Fazer e reparar móveis", "Montar cofragens para obras",
                  "Fazer tectos e coberturas de madeira", "Usar serra, plaina e berbequim",
                  "Medir, cortar e montar com precisão", "Envernizar e pintar madeira", "Montar cozinhas e roupeiros"],
        "work_ex": "Carpintaria Moderna, Matola, 2018-2024",
        "cert_ex": "curso de carpintaria no INEFP, 2017",
        "extras": [],
    },
    "electricista": {
        "name": "Electricista", "m": "Electricista", "f": "Electricista",
        "own_ex": "instalo cercas eléctricas",
        "words": ["electricista", "eletricista", "electricidade", "eletricidade"],
        "items": ["Fazer instalações eléctricas em casas", "Montar quadros eléctricos",
                  "Instalar tomadas, interruptores e iluminação", "Encontrar e reparar avarias",
                  "Ler esquemas eléctricos", "Cumprir regras de segurança", "Instalar painéis solares",
                  "Fazer manutenção eléctrica em empresas"],
        "work_ex": "Electro Serviços Lda, 2020-2024; trabalhos por conta própria, 2017-2020",
        "cert_ex": "curso de electricidade no INEFP, 2019",
        "extras": [],
    },
    "canalizador": {
        "name": "Canalizador(a)", "m": "Canalizador", "f": "Canalizadora",
        "own_ex": "desentupo fossas",
        "words": ["canalizador", "canalizadora", "picheleiro", "canalizacao"],
        "items": ["Instalar canos de água e esgoto", "Instalar loiças sanitárias e torneiras",
                  "Reparar fugas e entupimentos", "Instalar tanques, bombas e esquentadores",
                  "Ler plantas de canalização", "Soldar e colar tubos (PVC, PPR, cobre)",
                  "Fazer manutenção em prédios", "Instalar sistemas de rega"],
        "work_ex": "Águas e Obras Lda, 2019-2024",
        "cert_ex": "curso de canalização no INEFP, 2018",
        "extras": [],
    },
    "mecanico": {
        "name": "Mecânico(a)", "m": "Mecânico", "f": "Mecânica",
        "own_ex": "reparo ar condicionado de carros",
        "words": ["mecanico", "mecanica auto", "mecanico auto", "oficina"],
        "items": ["Fazer revisões e mudanças de óleo", "Diagnosticar avarias", "Reparar motores",
                  "Reparar travões e suspensão", "Reparar a parte eléctrica do carro",
                  "Usar máquina de diagnóstico", "Reparar caixas de velocidades",
                  "Atender clientes e fazer orçamentos"],
        "work_ex": "Oficina Auto Sol, Maputo, 2018-2024",
        "cert_ex": "curso de mecânica auto no Instituto Industrial, 2016",
        "extras": [("veiculos", "Veículos", "Com que veículos trabalha?", ["Ligeiros", "Pesados", "Ligeiros e pesados", "Motos"])],
    },
    "serralheiro": {
        "name": "Serralheiro(a)", "m": "Serralheiro", "f": "Serralheira",
        "own_ex": "faço coberturas de chapa",
        "words": ["serralheiro", "serralheira", "serralharia", "soldador", "soldadora", "soldadura"],
        "items": ["Soldar ferro e aço", "Fazer portões, grades e janelas de ferro", "Cortar e dobrar chapa e tubo",
                  "Montar estruturas metálicas", "Ler medidas e desenhos simples",
                  "Usar rebarbadora, berbequim e serrote", "Pintar e proteger o ferro contra ferrugem",
                  "Instalar e reparar portões e grades"],
        "work_ex": "Serralharia Progresso, Machava, 2018-2024; trabalhos por conta própria, 2015-2018",
        "cert_ex": "curso de serralharia e soldadura no INEFP, 2017",
        "extras": [("soldadura", "Soldadura", "Que soldadura faz?", ["Eléctrodo", "MIG / MAG", "Eléctrodo e MIG / MAG"])],
    },
    "motorista": {
        "name": "Motorista", "m": "Motorista", "f": "Motorista",
        "own_ex": "conduzo camiões-cisterna",
        "words": ["motorista", "condutor", "condutora", "chofer", "driver"],
        "items": ["Conduzir com segurança e pontualidade", "Transportar pessoas",
                  "Transportar e entregar mercadoria", "Fazer a manutenção básica do veículo",
                  "Conhecer bem as estradas da cidade", "Preencher guias e registos de viagem",
                  "Conduzir longas distâncias", "Carregar e descarregar com cuidado"],
        "work_ex": "motorista particular de uma família, 2020-2024; Transportes Lalgy, 2017-2020",
        "cert_ex": "curso de condução defensiva, 2022",
        "extras": [("carta", "Carta de condução", "Que carta de condução tem?",
                    ["Categoria B (ligeiros)", "Categoria C (pesados)", "Categoria D (passageiros)"]),
                   ("anos_conducao", "Anos a conduzir", "Há quanto tempo conduz?", ["Menos de 2 anos", "2 a 5 anos", "Mais de 5 anos"])],
    },
    "seguranca": {
        "name": "Segurança / Guarda", "m": "Segurança", "f": "Segurança",
        "own_ex": "trabalho com cão de guarda",
        "words": ["seguranca", "guarda", "vigilante", "guarda nocturno", "guarda noturno"],
        "items": ["Controlar entradas e saídas", "Fazer rondas", "Vigiar com câmaras (CCTV)",
                  "Registar ocorrências", "Responder a alarmes e emergências", "Revistar viaturas e volumes",
                  "Atender visitantes com educação", "Trabalhar por turnos e à noite"],
        "work_ex": "G4S, 2019-2024; guarda de um condomínio, 2016-2019",
        "cert_ex": "curso de segurança privada, 2019",
        "extras": [],
    },
    "empregada": {
        "name": "Empregado(a) doméstico(a)", "m": "Empregado doméstico", "f": "Empregada doméstica",
        "own_ex": "passo a ferro fatos",
        "words": ["empregada domestica", "empregado domestico", "domestica", "trabalhadora domestica",
                  "trabalho domestico", "mainata"],
        "items": ["Limpar e arrumar a casa", "Lavar e passar roupa", "Cozinhar refeições do dia-a-dia",
                  "Fazer compras no mercado", "Cuidar de crianças", "Cuidar de idosos",
                  "Tratar do jardim e quintal", "Receber visitas e atender o telefone"],
        "work_ex": "casa de uma família na Sommerschield, 2020-2024; casa de família na Matola, 2017-2020",
        "cert_ex": "curso de culinária, 2021",
        "extras": [("regime", "Regime preferido", "Prefere trabalhar como interna (dorme no emprego) ou externa?",
                    ["Interna", "Externa", "Qualquer uma"])],
    },
    "ama": {
        "name": "Ama / Babá", "m": "Cuidador de crianças", "f": "Ama",
        "own_ex": "conto histórias e ensino a ler",
        "words": ["ama", "baba", "babysitter", "cuidadora de criancas", "ama seca"],
        "items": ["Cuidar de bebés", "Cuidar de crianças pequenas", "Dar banho e preparar refeições",
                  "Levar e buscar na escola", "Ajudar com os trabalhos de casa", "Brincar e fazer actividades",
                  "Dar medicamentos nas horas certas", "Primeiros socorros básicos"],
        "work_ex": "ama numa família em Maputo, 2021-2024",
        "cert_ex": "curso de primeiros socorros da Cruz Vermelha, 2022",
        "extras": [("idades", "Idades das crianças", "Com que idades já trabalhou?", ["Bebés", "Crianças", "Bebés e crianças"])],
    },
    "cozinheiro": {
        "name": "Cozinheiro(a)", "m": "Cozinheiro", "f": "Cozinheira",
        "own_ex": "faço bolos de aniversário",
        "words": ["cozinheiro", "cozinheira", "cozinha", "chef"],
        "items": ["Preparar pratos moçambicanos", "Preparar pratos internacionais", "Fazer pão e pastelaria",
                  "Planear menus e compras", "Cumprir regras de higiene alimentar", "Controlar o stock da cozinha",
                  "Cozinhar para eventos", "Trabalhar sob pressão num restaurante"],
        "work_ex": "Restaurante Costa do Sol, 2019-2024",
        "cert_ex": "curso de cozinha na Escola de Hotelaria, 2018",
        "extras": [],
    },
    "empregado_mesa": {
        "name": "Empregado(a) de mesa", "m": "Empregado de mesa", "f": "Empregada de mesa",
        "own_ex": "faço serviço de quartos",
        "words": ["empregado de mesa", "empregada de mesa", "garcom", "garconete", "waiter", "servir mesas"],
        "items": ["Atender clientes com simpatia", "Anotar e servir pedidos", "Preparar e arrumar mesas",
                  "Servir bebidas", "Receber pagamentos e dar troco", "Conhecer o menu e recomendar pratos",
                  "Trabalhar em eventos e banquetes", "Atender em inglês"],
        "work_ex": "Hotel Cardoso, 2020-2024; restaurante em Inhambane, 2018-2020",
        "cert_ex": "curso de mesa e bar na Escola de Hotelaria, 2019",
        "extras": [],
    },
    "servente": {
        "name": "Servente / Auxiliar de limpeza", "m": "Servente", "f": "Servente",
        "own_ex": "limpo piscinas",
        "words": ["servente", "auxiliar de limpeza", "limpeza", "faxineira", "faxineiro", "empregada de limpeza"],
        "items": ["Limpar escritórios e casas de banho", "Usar produtos e máquinas de limpeza",
                  "Lavar pavimentos e vidros", "Recolher e separar o lixo", "Repor papel, sabão e materiais",
                  "Limpar cozinhas e refeitórios", "Ajudar em obras", "Cumprir horários e turnos"],
        "work_ex": "empresa de limpeza Limpa Bem, 2019-2024",
        "cert_ex": "formação em higiene e segurança no trabalho, 2021",
        "extras": [],
    },
    "assistente": {
        "name": "Assistente administrativo(a)", "m": "Assistente administrativo", "f": "Assistente administrativa",
        "own_ex": "trato do correio",
        "words": ["assistente administrativo", "assistente administrativa", "assistente", "secretaria",
                  "secretario", "administrativo", "administrativa"],
        "items": ["Atender o telefone e receber visitas", "Organizar e arquivar documentos",
                  "Escrever cartas e emails", "Usar Word e Excel", "Marcar reuniões e gerir agendas",
                  "Tratar de compras e facturas", "Registar dados no computador", "Apoiar a contabilidade"],
        "work_ex": "Escritório de Advogados Silva, 2020-2024",
        "cert_ex": "curso de informática na Escola Profissional, 2019",
        "extras": [],
    },
    "vendedor": {
        "name": "Vendedor(a) / Caixa", "m": "Vendedor", "f": "Vendedora",
        "own_ex": "vendo no mercado grossista",
        "words": ["vendedor", "vendedora", "caixa", "operador de caixa", "operadora de caixa", "balconista",
                  "atendente de loja", "repositor"],
        "items": ["Atender e aconselhar clientes", "Operar a caixa e receber pagamentos",
                  "Receber por M-Pesa, e-Mola e cartão", "Repor e arrumar produtos", "Controlar stock e validades",
                  "Fechar a caixa no fim do dia", "Vender por telefone ou WhatsApp", "Atingir metas de vendas"],
        "work_ex": "Shoprite, 2020-2024; loja de roupa na Baixa, 2018-2020",
        "cert_ex": "curso de atendimento ao cliente, 2021",
        "extras": [],
    },
}
ORDER = list(TEMPLATES)


def find(msg):
    """The template key for a number from the list or a job name in the
    message ('sou motorista', 'cv de pedreiro'); None if none fits."""
    n = norm(re.sub(r"\(as?\)", "", msg)).strip()      # "Empregado(a) de mesa" -> "empregado de mesa"
    if n.isdigit():
        i = int(n)
        return ORDER[i - 1] if 1 <= i <= len(ORDER) else None
    padded = f" {n} "
    best = None
    for key in ORDER:
        for w in map(norm, TEMPLATES[key]["words"]):
            if f" {w} " in padded and (best is None or len(w) > best[1]):
                best = (key, len(w))         # the longest match: "empregada de mesa" over "empregada"
    return best[0] if best else None


def form(key, msg):
    """'m' or 'f' when the message names the job in one form ('pedreira',
    'empregado doméstico'), else None (a number, or the same word for both)."""
    tpl = TEMPLATES[key]
    if tpl["m"] == tpl["f"]:
        return None
    n = f" {norm(re.sub(r'[(]as?[)]', '', msg))} "
    for g in ("f", "m"):
        word = norm(tpl[g].split()[0])
        if f" {word} " in n:
            return g
    return None
