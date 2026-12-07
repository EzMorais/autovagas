"""Geração de ambiente de demonstração com dados 100% fictícios (`autovagas demo`)."""

from __future__ import annotations

import importlib.resources
import json
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

from autovagas.auditoria import gerar_e_auditar_curriculo
from autovagas.config import (
    LLMConfig,
    PapeisLLM,
    Perfil,
    ProvedorLLMConfig,
    Regras,
    carregar_perfil,
    carregar_regras,
    salvar_llm_config,
    salvar_perfil,
    salvar_regras,
)
from autovagas.curriculo import CurriculoGerado, exportar_curriculo
from autovagas.db import RepositorioVagas
from autovagas.llm.base import FakeLLM
from autovagas.vagas import Vaga


def _copiar_recurso_yaml(nome: str, destino: Path) -> None:
    origem = importlib.resources.files("autovagas").joinpath("data", nome)
    destino.write_text(origem.read_text(encoding="utf-8"), encoding="utf-8")


def _configurar_llm_demo(destino: Path) -> LLMConfig:
    cfg = LLMConfig(
        max_tentativas=2,
        backoff_inicial=0.5,
        papeis=PapeisLLM(
            redator=["falso", "openai_padrao"],
            auditor=["falso", "anthropic_auditor"],
            extrator=["falso", "openai_padrao"],
        ),
        provedores={
            "falso": ProvedorLLMConfig(
                nome="falso",
                tipo="falso",
                modelo="deterministico-local",
            ),
            "openai_padrao": ProvedorLLMConfig(
                nome="openai_padrao",
                tipo="openai",
                modelo="gpt-4o-mini",
                base_url="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
                temperatura=0.2,
            ),
            "anthropic_auditor": ProvedorLLMConfig(
                nome="anthropic_auditor",
                tipo="anthropic",
                modelo="claude-haiku-5-5",
                api_key_env="ANTHROPIC_API_KEY",
                temperatura=0.1,
            ),
            "gemini_exemplo": ProvedorLLMConfig(
                nome="gemini_exemplo",
                tipo="gemini",
                modelo="gemini-2.0-flash",
                api_key_env="GEMINI_API_KEY",
            ),
            "ollama_local": ProvedorLLMConfig(
                nome="ollama_local",
                tipo="ollama",
                modelo="llama3.1",
                base_url="http://localhost:11434",
            ),
        },
    )
    salvar_llm_config(cfg, destino)
    return cfg


def _vagas_ficticias(hoje: date) -> list[dict]:
    """Retorna 25 vagas inteiramente fictícias distribuídas em todos os status."""
    return [
        # PRONTA (5)
        {
            "empresa": "Empresa Alfa",
            "titulo": "Analista de Operações Júnior",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "hibrido",
            "fonte": "gupy",
            "dias_atras": 1,
            "status": "PRONTA",
            "obs": "Aprovado na auditoria em 1 rodada(s).",
            "descricao": (
                "Atuação no acompanhamento de indicadores operacionais, padronização de rotinas, "
                "organização de planilhas e suporte a equipes multidisciplinares em Cidade Exemplo/UF."
            ),
        },
        {
            "empresa": "Beta Logística",
            "titulo": "Assistente de Processos Operacionais",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "presencial",
            "fonte": "manual",
            "dias_atras": 1,
            "status": "PRONTA",
            "obs": "Aprovado na auditoria em 1 rodada(s).",
            "descricao": (
                "Responsável por controle de pedidos, conferência de documentos fiscais, "
                "atualização de planilhas eletrônicas e apoio às rotinas administrativas."
            ),
        },
        {
            "empresa": "Grupo Horizonte",
            "titulo": "Analista Administrativo",
            "cidade": "Outra Cidade/UF",
            "modalidade": "hibrido",
            "fonte": "gupy",
            "dias_atras": 2,
            "status": "PRONTA",
            "obs": "Aprovado na auditoria em 1 rodada(s).",
            "descricao": (
                "Padronização de fluxos internos, atendimento a clientes e fornecedores, "
                "relatórios de acompanhamento e apoio à coordenação."
            ),
        },
        {
            "empresa": "Inova Distribuidora",
            "titulo": "Assistente de Atendimento e Suporte",
            "cidade": "Remoto",
            "modalidade": "remoto",
            "fonte": "manual",
            "dias_atras": 2,
            "status": "PRONTA",
            "obs": "Aprovado na auditoria em 1 rodada(s).",
            "descricao": (
                "Atendimento a clientes e fornecedores, registro de solicitações em sistema interno "
                "e acompanhamento de prazos operacionais."
            ),
        },
        {
            "empresa": "Delta Indústria",
            "titulo": "Analista de Controle Operacional",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "presencial",
            "fonte": "csv",
            "dias_atras": 3,
            "status": "PRONTA",
            "obs": "Aprovado na auditoria em 1 rodada(s).",
            "descricao": (
                "Monitoramento de indicadores diários de operações, conciliação de registros e "
                "elaboração de apresentações para reuniões semanais."
            ),
        },
        # ENVIADA (6) - distribuídas nos últimos dias para gráfico de envios/dia
        {
            "empresa": "EcoSoluções Serviços",
            "titulo": "Analista de Processos Administrativos",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "hibrido",
            "fonte": "gupy",
            "dias_atras": 0,
            "status": "ENVIADA",
            "obs": "Candidatura enviada pelo portal da empresa.",
            "descricao": (
                "Mapeamento e documentação de procedimentos internos, controle de indicadores e "
                "suporte operacional às áreas administrativas."
            ),
        },
        {
            "empresa": "Fênix Suprimentos",
            "titulo": "Assistente de Operações e Compras",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "presencial",
            "fonte": "manual",
            "dias_atras": 0,
            "status": "ENVIADA",
            "obs": "Currículo anexado e formulário preenchido.",
            "descricao": (
                "Apoio em rotinas de compras, conciliação de notas, cadastro de fornecedores e "
                "acompanhamento de prazos de entrega."
            ),
        },
        {
            "empresa": "Comércio Modelo Ltda",
            "titulo": "Analista de Atendimento ao Cliente",
            "cidade": "Outra Cidade/UF",
            "modalidade": "hibrido",
            "fonte": "gupy",
            "dias_atras": 1,
            "status": "ENVIADA",
            "obs": "Envio confirmado por e-mail.",
            "descricao": (
                "Relacionamento com clientes, tratamento de chamados de suporte e "
                "organização de filas de atendimento."
            ),
        },
        {
            "empresa": "Jota Transportes",
            "titulo": "Assistente de Indicadores Logísticos",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "presencial",
            "fonte": "manual",
            "dias_atras": 2,
            "status": "ENVIADA",
            "obs": "Candidatura enviada; retorno previsto em 7 dias.",
            "descricao": (
                "Atualização diária de planilhas de entregas, controle de ocorrências e "
                "comunicação com equipe operacional."
            ),
        },
        {
            "empresa": "Lumen Sistemas",
            "titulo": "Analista de Suporte Operacional",
            "cidade": "Remoto",
            "modalidade": "remoto",
            "fonte": "gupy",
            "dias_atras": 4,
            "status": "ENVIADA",
            "obs": "Enviada via portal Gupy.",
            "descricao": (
                "Suporte a usuários em sistemas internos, documentação de fluxos de trabalho e "
                "acompanhamento de chamados."
            ),
        },
        {
            "empresa": "Meta Operações",
            "titulo": "Assistente Administrativo Pleno",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "hibrido",
            "fonte": "csv",
            "dias_atras": 5,
            "status": "ENVIADA",
            "obs": "Candidatura registrada.",
            "descricao": (
                "Organização de arquivos, conferência fiscal, relatórios administrativos e "
                "atendimento a demandas internas."
            ),
        },
        # ENTREVISTA (3)
        {
            "empresa": "Nova Gestão S.A.",
            "titulo": "Analista de Operações",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "hibrido",
            "fonte": "gupy",
            "dias_atras": 3,
            "status": "ENTREVISTA",
            "obs": "Entrevista online marcada com RH para quinta-feira às 14h.",
            "descricao": (
                "Acompanhamento de indicadores, padronização de processos e interface entre "
                "operações e atendimento."
            ),
        },
        {
            "empresa": "Omega Atendimento",
            "titulo": "Especialista em Suporte ao Cliente",
            "cidade": "Remoto",
            "modalidade": "remoto",
            "fonte": "manual",
            "dias_atras": 4,
            "status": "ENTREVISTA",
            "obs": "Segunda etapa agendada com a liderança da área.",
            "descricao": (
                "Atendimento consultivo, resolução de pendências de clientes e elaboração de "
                "guias operacionais."
            ),
        },
        {
            "empresa": "Prisma Engenharia",
            "titulo": "Assistente Administrativo de Projetos",
            "cidade": "Outra Cidade/UF",
            "modalidade": "hibrido",
            "fonte": "gupy",
            "dias_atras": 6,
            "status": "ENTREVISTA",
            "obs": "Conversa inicial concluída; aguardando retorno da etapa técnica.",
            "descricao": (
                "Apoio administrativo à equipe de projetos, controle de prazos e organização "
                "documental."
            ),
        },
        # PENDENTE (3)
        {
            "empresa": "Kapa Consultoria",
            "titulo": "Analista de Processos",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "hibrido",
            "fonte": "manual",
            "dias_atras": 1,
            "status": "PENDENTE",
            "obs": "Exige resolução manual de CAPTCHA.",
            "descricao": (
                "Padronização de processos administrativos e análise de indicadores. "
                "O portal solicita verificação CAPTCHA no envio."
            ),
        },
        {
            "empresa": "Vértice Serviços",
            "titulo": "Assistente de Relacionamento",
            "cidade": "Remoto",
            "modalidade": "remoto",
            "fonte": "gupy",
            "dias_atras": 2,
            "status": "PENDENTE",
            "obs": "Exige teste de personalidade/comportamental manual.",
            "descricao": (
                "Atendimento multicanal e suporte a clientes. Etapa obrigatória de teste de "
                "personalidade no portal."
            ),
        },
        {
            "empresa": "Sol Nascente Comércio",
            "titulo": "Auxiliar Administrativo",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "presencial",
            "fonte": "manual",
            "dias_atras": 3,
            "status": "PENDENTE",
            "obs": "Exige criação de conta/senha pelo usuário.",
            "descricao": (
                "Rotinas administrativas, controle de pedidos e atendimento. Necessário "
                "cadastrar senha própria no portal."
            ),
        },
        # PENDENTE_REVISAO (2)
        {
            "empresa": "Atlântico Logística",
            "titulo": "Analista de Operações e KPIs",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "hibrido",
            "fonte": "manual",
            "dias_atras": 1,
            "status": "PENDENTE_REVISAO",
            "obs": "Revisão necessária: Termo/ferramenta/empresa 'PowerBI' não encontrado no perfil.",
            "descricao": (
                "Análise de indicadores operacionais, planilhas avançadas e painéis gerenciais "
                "com foco em eficiência."
            ),
            "problemas_regras": ["Termo/ferramenta/empresa 'PowerBI' não encontrado no perfil."],
            "problemas_llm": ["Mencionou ferramenta analítica não declarada no perfil original."],
        },
        {
            "empresa": "Conecta Atendimento",
            "titulo": "Analista de Suporte e Processos",
            "cidade": "Remoto",
            "modalidade": "remoto",
            "fonte": "gupy",
            "dias_atras": 2,
            "status": "PENDENTE_REVISAO",
            "obs": "Revisão necessária: Uso de frase proibida: 'altamente motivada'.",
            "descricao": (
                "Suporte a clientes corporativos, documentação de procedimentos e melhoria de "
                "fluxos de atendimento."
            ),
            "problemas_regras": ["Uso de frase proibida: 'altamente motivada'."],
            "problemas_llm": ["Resumo contém expressão listada nas frases proibidas de regras.yaml."],
        },
        # RECUSADA (2)
        {
            "empresa": "Estrela Distribuição",
            "titulo": "Assistente de Operações",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "presencial",
            "fonte": "manual",
            "dias_atras": 7,
            "status": "RECUSADA",
            "obs": "Empresa encerrou a posição após seleção interna.",
            "descricao": "Acompanhamento de pedidos e conferência de documentação fiscal.",
        },
        {
            "empresa": "Norte Sul Serviços",
            "titulo": "Analista Administrativo Júnior",
            "cidade": "Outra Cidade/UF",
            "modalidade": "hibrido",
            "fonte": "csv",
            "dias_atras": 8,
            "status": "RECUSADA",
            "obs": "Agradecimento recebido; perfil não selecionado nesta etapa.",
            "descricao": "Rotinas administrativas gerais, planilhas e atendimento a fornecedores.",
        },
        # PULADA (2)
        {
            "empresa": "Empresa Bloqueada S.A.",
            "titulo": "Analista de Operações",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "presencial",
            "fonte": "gupy",
            "dias_atras": 2,
            "status": "PULADA",
            "obs": "Empresa bloqueada pela regra: Empresa Bloqueada S.A..",
            "descricao": "Gestão de processos internos e acompanhamento de equipe.",
        },
        {
            "empresa": "Distante Tecnologia",
            "titulo": "Assistente de Suporte",
            "cidade": "Cidade Distante/ZZ",
            "modalidade": "presencial",
            "fonte": "manual",
            "dias_atras": 4,
            "status": "PULADA",
            "obs": "Cidade 'Cidade Distante/ZZ' fora das cidades aceitas.",
            "descricao": "Atendimento presencial ao usuário e registro de chamados.",
        },
        # NOVA (2)
        {
            "empresa": "Horizonte Azul Ltda",
            "titulo": "Analista de Operações e Atendimento",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "hibrido",
            "fonte": "manual",
            "dias_atras": 0,
            "status": "NOVA",
            "obs": "Aguardando execução da pipeline.",
            "descricao": (
                "Acompanhamento de indicadores operacionais, padronização de rotinas e "
                "suporte a clientes e fornecedores."
            ),
        },
        {
            "empresa": "Brasil Modelo Serviços",
            "titulo": "Assistente de Processos e Suporte",
            "cidade": "Remoto",
            "modalidade": "remoto",
            "fonte": "gupy",
            "dias_atras": 0,
            "status": "NOVA",
            "obs": "Aguardando execução da pipeline.",
            "descricao": (
                "Organização de fluxos administrativos, atendimento remoto a clientes e "
                "atualização de relatórios em planilhas."
            ),
        },
    ]


def criar_demo(pasta: Path = Path("demo"), force: bool = False) -> tuple[Path, int]:
    """Cria uma pasta completa de demonstração com ~25 vagas fictícias e currículos gerados."""
    pasta = pasta.resolve()
    if pasta.exists() and (pasta / "dados" / "autovagas.db").exists():
        if not force:
            raise FileExistsError(
                f"A pasta '{pasta}' já contém dados. Use --force para recriar a demonstração."
            )
        shutil.rmtree(pasta / "dados", ignore_errors=True)
        shutil.rmtree(pasta / "saida", ignore_errors=True)

    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "dados").mkdir(exist_ok=True)
    (pasta / "saida").mkdir(exist_ok=True)

    perfil_path = pasta / "perfil.yaml"
    regras_path = pasta / "regras.yaml"
    llm_path = pasta / "llm.yaml"

    _copiar_recurso_yaml("perfil.example.yaml", perfil_path)
    _copiar_recurso_yaml("regras.example.yaml", regras_path)
    perfil: Perfil = carregar_perfil(perfil_path)
    regras: Regras = carregar_regras(regras_path)
    regras.areas = {
        "operacoes": ["operacoes", "processos", "indicadores", "compras", "logistic"],
        "atendimento": ["atendimento", "suporte", "relacionamento", "chamados"],
        "administrativo": ["administrativo", "fiscais", "documentos", "arquivos"],
    }
    if not regras.tipos_vaga_excluidos:
        regras.tipos_vaga_excluidos = ["estagio", "temporario"]
    salvar_perfil(perfil, perfil_path)
    salvar_regras(regras, regras_path)
    _configurar_llm_demo(llm_path)

    repo = RepositorioVagas(pasta / "dados" / "autovagas.db")
    llm_falso = FakeLLM()
    hoje = date.today()
    itens = _vagas_ficticias(hoje)

    for idx, item in enumerate(itens, start=1):
        data_vaga = hoje - timedelta(days=int(item["dias_atras"]))
        timestamp = datetime.combine(data_vaga, datetime.min.time().replace(hour=9 + (idx % 9))).isoformat(
            timespec="seconds"
        )
        vaga = repo.adicionar(
            Vaga(
                empresa=item["empresa"],
                titulo=item["titulo"],
                cidade=item["cidade"],
                modalidade=item["modalidade"],
                link=f"https://portal.exemplo.com/vagas/{idx}",
                fonte=item["fonte"],
                descricao=item["descricao"],
                data_publicacao=data_vaga,
                status=item["status"],
                observacao=item["obs"],
                criado_em=timestamp,
                atualizado_em=timestamp,
            )
        )
        assert vaga.id is not None

        if item["status"] in {"PRONTA", "ENVIADA", "ENTREVISTA", "PENDENTE_REVISAO", "RECUSADA"}:
            aud = gerar_e_auditar_curriculo(
                perfil=perfil,
                vaga=vaga,
                regras=regras,
                redator=llm_falso,
                auditor=llm_falso,
                max_rodadas=1,
            )
            conteudo = aud.conteudo
            problemas_regras = list(item.get("problemas_regras") or [])
            problemas_llm = list(item.get("problemas_llm") or [])
            aprovado = not (problemas_regras or problemas_llm)
            if item["status"] == "PENDENTE_REVISAO" and isinstance(conteudo, CurriculoGerado):
                if "PowerBI" in " ".join(problemas_regras):
                    conteudo.resumo = (
                        f"{conteudo.resumo} Experiência adicional com painéis analíticos PowerBI."
                    )
                elif "altamente motivada" in " ".join(problemas_regras):
                    conteudo.resumo = (
                        f"Profissional altamente motivada. {conteudo.resumo}"
                    )

            html_path, _, _ = exportar_curriculo(
                perfil=perfil,
                vaga=vaga,
                conteudo=conteudo,
                pasta_saida=pasta / "saida",
                gerar_pdf=False,
            )
            auditoria_json = json.dumps(
                {
                    "aprovado": aprovado,
                    "rodadas": 1,
                    "problemas_regras": problemas_regras,
                    "problemas_llm": problemas_llm,
                    "problemas": [*problemas_regras, *problemas_llm],
                },
                ensure_ascii=False,
            )
            # Preserva data simulada para que o gráfico por dia mostre distribuição realista
            repo.atualizar_status(
                vaga.id,
                item["status"],
                observacao=item["obs"],
                curriculo_html=str(html_path),
                curriculo_json=conteudo.model_dump_json(),
                auditoria_json=auditoria_json,
            )
            with repo._conectar() as conn:  # noqa: SLF001
                conn.execute(
                    "UPDATE vagas SET atualizado_em = ?, criado_em = ? WHERE id = ?",
                    (timestamp, timestamp, vaga.id),
                )

    return pasta, len(itens)
