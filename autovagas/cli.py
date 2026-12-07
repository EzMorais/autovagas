"""Interface de linha de comando (`autovagas`) usando Typer."""

from __future__ import annotations

import importlib.resources
import webbrowser
from pathlib import Path
from typing import Optional

import typer

from autovagas.agendador import AgendadorPipeline
from autovagas.config import carregar_llm_config, carregar_perfil, carregar_regras
from autovagas.db import RepositorioVagas
from autovagas.demo import criar_demo
from autovagas.fontes import construir_fontes
from autovagas.hub import gerar_hub, servir_hub
from autovagas.llm.factory import criar_llm_para_papel
from autovagas.pipeline import EnviadorManual, rodar_pipeline
from autovagas.telegram_bot import BotTelegram, criar_telegram_se_configurado
from autovagas.vagas import extrair_vaga_texto
from autovagas.web import servir_app

app = typer.Typer(
    name="autovagas",
    help="Pipeline open source para busca, filtragem, geração e auditoria de currículos por vaga.",
    no_args_is_help=True,
)
vaga_app = typer.Typer(help="Comandos para cadastrar, listar e importar/exportar vagas.", no_args_is_help=True)
app.add_typer(vaga_app, name="vaga")


def _copiar_exemplo(nome_origem: str, destino: Path, force: bool) -> bool:
    if destino.exists() and not force:
        return False
    origem = importlib.resources.files("autovagas").joinpath("data", nome_origem)
    destino.write_text(origem.read_text(encoding="utf-8"), encoding="utf-8")
    return True


@app.command()
def init(
    force: bool = typer.Option(False, "--force", help="Sobrescreve arquivos existentes."),
) -> None:
    """Inicializa perfil.yaml, regras.yaml e llm.yaml na pasta atual com exemplos fictícios."""
    mapeamento = [
        ("perfil.example.yaml", Path("perfil.yaml")),
        ("regras.example.yaml", Path("regras.yaml")),
        ("llm.example.yaml", Path("llm.yaml")),
    ]
    for origem, destino in mapeamento:
        criado = _copiar_exemplo(origem, destino, force=force)
        if criado:
            typer.echo(f"Criado: {destino}")
        else:
            typer.echo(f"Mantido (já existe): {destino}")
    Path("dados").mkdir(exist_ok=True)
    Path("saida").mkdir(exist_ok=True)
    typer.echo("Projeto inicializado. Edite perfil.yaml, regras.yaml e llm.yaml antes de usar LLMs reais.")


@vaga_app.command("add")
def vaga_add(
    texto: Path = typer.Option(..., "--texto", help="Arquivo .txt com o anúncio da vaga."),
    url: str = typer.Option("", "--url", help="Link público da vaga."),
    fonte: str = typer.Option("manual", "--fonte", help="Nome da fonte/plataforma."),
    llm: Optional[str] = typer.Option(None, "--llm", help="Override de provedor (ex.: falso)."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
    llm_config: Path = typer.Option(Path("llm.yaml"), "--llm-config", help="Caminho de llm.yaml."),
) -> None:
    """Extrai os dados de um anúncio em texto via LLM e registra no banco."""
    if not texto.exists():
        typer.echo(f"Arquivo não encontrado: {texto}", err=True)
        raise typer.Exit(code=1)

    if llm == "falso":
        extrator = criar_llm_para_papel(carregar_llm_config(llm_config) if llm_config.exists() else carregar_llm_config_padrao(), "extrator", override="falso")
    else:
        cfg_llm = carregar_llm_config(llm_config)
        extrator = criar_llm_para_papel(cfg_llm, "extrator", override=llm)

    vaga = extrair_vaga_texto(texto.read_text(encoding="utf-8"), llm=extrator, url=url, fonte=fonte)
    repo = RepositorioVagas(db)
    salva = repo.adicionar(vaga)
    typer.echo(f"Vaga #{salva.id} salva: {salva.empresa} – {salva.titulo} ({salva.cidade}, {salva.modalidade})")


def carregar_llm_config_padrao():
    from autovagas.config import LLMConfig

    return LLMConfig()


@vaga_app.command("list")
def vaga_list(
    status: Optional[str] = typer.Option(None, "--status", help="Filtra por status."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
) -> None:
    """Lista vagas registradas no banco SQLite."""
    repo = RepositorioVagas(db)
    vagas = repo.listar(status=status)
    if not vagas:
        typer.echo("Nenhuma vaga registrada.")
        return
    for v in vagas:
        typer.echo(f"#{v.id} [{v.status}] {v.empresa} – {v.titulo} | {v.cidade} ({v.modalidade}) | {v.observacao}")


@vaga_app.command("import-csv")
def vaga_import_csv(
    arquivo: Path = typer.Argument(..., help="Caminho do CSV de entrada."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
) -> None:
    """Importa vagas de um CSV para o SQLite."""
    repo = RepositorioVagas(db)
    qtd = repo.importar_csv(arquivo)
    typer.echo(f"{qtd} vaga(s) importada(s).")


@vaga_app.command("export-csv")
def vaga_export_csv(
    arquivo: Path = typer.Argument(Path("dados/vagas.csv"), help="Caminho do CSV de saída."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
) -> None:
    """Exporta todas as vagas do SQLite para CSV."""
    repo = RepositorioVagas(db)
    destino = repo.exportar_csv(arquivo)
    typer.echo(f"Exportado para: {destino}")


@app.command()
def buscar(
    gupy: list[str] = typer.Option([], "--gupy", help="URL pública de portal Gupy para buscar."),
    regras_path: Path = typer.Option(Path("regras.yaml"), "--regras", help="Caminho de regras.yaml."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
) -> None:
    """Busca vagas nas fontes plugáveis configuradas e salva novas no banco."""
    regras = carregar_regras(regras_path)
    repo = RepositorioVagas(db)
    fontes = construir_fontes(regras, gupy_extras=gupy)
    novas = 0
    for fonte in fontes:
        for vaga in fonte.buscar(regras):
            if not repo.existe_duplicata(vaga):
                repo.adicionar(vaga)
                novas += 1
    typer.echo(f"Busca concluída: {novas} nova(s) vaga(s) salva(s).")


@app.command()
def rodar(
    llm: Optional[str] = typer.Option(None, "--llm", help="Override de provedor para todos os papéis (ex.: falso)."),
    gupy: list[str] = typer.Option([], "--gupy", help="URL pública de portal Gupy para buscar antes de filtrar."),
    max_rodadas: int = typer.Option(2, "--max-rodadas", min=1, help="Máximo de rodadas de correção na auditoria."),
    sem_pdf: bool = typer.Option(False, "--sem-pdf", help="Gera apenas HTML sem tentar PDF."),
    perfil_path: Path = typer.Option(Path("perfil.yaml"), "--perfil", help="Caminho de perfil.yaml."),
    regras_path: Path = typer.Option(Path("regras.yaml"), "--regras", help="Caminho de regras.yaml."),
    llm_path: Path = typer.Option(Path("llm.yaml"), "--llm-config", help="Caminho de llm.yaml."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
    saida: Path = typer.Option(Path("saida"), "--saida", help="Pasta de saída dos currículos."),
) -> None:
    """Executa buscar -> filtrar -> gerar -> auditar -> marcar PRONTA."""
    perfil = carregar_perfil(perfil_path)
    regras = carregar_regras(regras_path)
    cfg_llm = carregar_llm_config(llm_path) if llm_path.exists() else carregar_llm_config_padrao()
    redator = criar_llm_para_papel(cfg_llm, "redator", override=llm)
    auditor = criar_llm_para_papel(cfg_llm, "auditor", override=llm)
    repo = RepositorioVagas(db)
    fontes = construir_fontes(regras, gupy_extras=gupy)
    resumo = rodar_pipeline(
        perfil=perfil,
        regras=regras,
        repo=repo,
        redator=redator,
        auditor=auditor,
        fontes=fontes,
        pasta_saida=saida,
        max_rodadas=max_rodadas,
        gerar_pdf=not sem_pdf,
    )
    typer.echo(
        f"Pipeline concluída: buscadas={resumo.buscadas}, novas={resumo.novas_salvas}, "
        f"prontas={resumo.prontas}, puladas={resumo.puladas}, "
        f"pendentes={resumo.pendentes}, pendente_revisao={resumo.pendentes_revisao}."
    )
    for aviso in resumo.avisos:
        typer.echo(f"Aviso: {aviso}")


@app.command()
def status(
    vaga_id: int = typer.Argument(..., help="ID da vaga no banco."),
    novo_status: str = typer.Argument(..., help="Novo status (PRONTA, ENVIADA, ENTREVISTA, PENDENTE, RECUSADA, PULADA)."),
    obs: Optional[str] = typer.Option(None, "--obs", help="Observação opcional."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
) -> None:
    """Atualiza o status e observação de uma vaga."""
    repo = RepositorioVagas(db)
    atualizada = repo.atualizar_status(vaga_id, novo_status, observacao=obs)
    typer.echo(f"Vaga #{atualizada.id} atualizada para {atualizada.status}.")


@app.command()
def enviar(
    vaga_id: int = typer.Argument(..., help="ID da vaga para envio manual."),
    no_open: bool = typer.Option(False, "--no-open", help="Não abre o navegador automaticamente."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
) -> None:
    """Prepara o envio manual (abre o link e copia o caminho do PDF/HTML)."""
    repo = RepositorioVagas(db)
    vaga = repo.obter(vaga_id)
    if vaga is None:
        typer.echo(f"Vaga #{vaga_id} não encontrada.", err=True)
        raise typer.Exit(code=1)

    enviador = EnviadorManual(abrir_navegador=not no_open)
    pdf_path = Path(vaga.curriculo_pdf) if vaga.curriculo_pdf else None
    html_path = Path(vaga.curriculo_html) if vaga.curriculo_html else None
    res = enviador.enviar(vaga, caminho_pdf=pdf_path, caminho_html=html_path)
    if not res.sucesso:
        repo.atualizar_status(vaga_id, res.status_sugerido, observacao=res.mensagem)
    typer.echo(res.mensagem)


@app.command()
def hub(
    serve: bool = typer.Option(False, "--serve", help="Inicia servidor HTTP local."),
    port: int = typer.Option(8765, "--port", help="Porta do servidor local."),
    no_open: bool = typer.Option(False, "--no-open", help="Não abre o navegador automaticamente."),
    db: Path = typer.Option(Path("dados/autovagas.db"), "--db", help="Caminho do SQLite."),
    saida: Path = typer.Option(Path("saida/hub.html"), "--saida", help="Caminho do arquivo hub.html."),
) -> None:
    """Gera o hub estático ou inicia o servidor local (--serve)."""
    repo = RepositorioVagas(db)
    if serve:
        typer.echo(f"Servindo hub em http://127.0.0.1:{port}/ (Ctrl+C para encerrar)")
        servir_hub(repo, destino_html=saida, port=port, abrir=not no_open)
        return

    destino = gerar_hub(repo, destino_html=saida)
    typer.echo(f"Hub gerado em: {destino}")
    if not no_open:
        webbrowser.open(destino.resolve().as_uri())


@app.command()
def agendar(
    pasta: Path = typer.Option(Path("."), "--pasta", help="Pasta do projeto AutoVagas."),
    uma_vez: bool = typer.Option(False, "--uma-vez", help="Verifica uma vez, executa se devido e encerra."),
    intervalo_check: float = typer.Option(60.0, "--intervalo-check", min=1.0, help="Intervalo de verificação em segundos."),
    llm: Optional[str] = typer.Option(None, "--llm", help="Override de provedor para todos os papéis."),
    max_rodadas: int = typer.Option(2, "--max-rodadas", min=1, help="Máximo de rodadas na auditoria."),
    sem_pdf: bool = typer.Option(False, "--sem-pdf", help="Gera apenas HTML sem tentar PDF."),
) -> None:
    """Executa o agendador automático da pipeline conforme regras.yaml."""
    import time

    _, notif_tg = criar_telegram_se_configurado(pasta)
    ag = AgendadorPipeline(
        pasta_base=pasta,
        llm_override=llm,
        max_rodadas=max_rodadas,
        gerar_pdf=not sem_pdf,
        log_fn=typer.echo,
        notificador=notif_tg,
    )
    if uma_vez:
        rodou = ag.executar_se_devido()
        if not rodou:
            typer.echo("Agendador: nenhuma execução devida neste momento.")
        return

    typer.echo("Agendador AutoVagas em execução (Ctrl+C para encerrar)...")
    try:
        while True:
            ag.executar_se_devido()
            time.sleep(intervalo_check)
    except KeyboardInterrupt:
        typer.echo("Agendador encerrado.")


@app.command()
def telegram(
    pasta: Path = typer.Option(Path("."), "--pasta", help="Pasta do projeto AutoVagas."),
    uma_vez: bool = typer.Option(False, "--uma-vez", help="Executa apenas um ciclo de polling e encerra."),
    llm: Optional[str] = typer.Option(None, "--llm", help="Override de provedor LLM (ex.: falso)."),
) -> None:
    """Inicia o bot do Telegram via long polling (token em AUTOVAGAS_TELEGRAM_TOKEN)."""
    import os

    regras_path = pasta / "regras.yaml"
    regras = carregar_regras(regras_path) if regras_path.exists() else None
    env_nome = regras.notificacoes.telegram_env if regras else "AUTOVAGAS_TELEGRAM_TOKEN"
    token = os.environ.get(env_nome, "").strip()
    if not token:
        typer.echo(f"Variável de ambiente '{env_nome}' não definida.", err=True)
        raise typer.Exit(code=1)

    bot = BotTelegram(token=token, pasta_base=pasta, llm_override=llm, log_fn=typer.echo)
    if uma_vez:
        try:
            qtd = bot.executar_ciclo_polling(timeout=1)
            typer.echo(f"Telegram: {qtd} atualização(ões) processada(s).")
        finally:
            bot.parar()
        return

    typer.echo("Bot do Telegram AutoVagas em execução via long polling (Ctrl+C para encerrar)...")
    try:
        while True:
            bot.executar_ciclo_polling(timeout=25)
    except KeyboardInterrupt:
        bot.parar()
        typer.echo("Bot do Telegram encerrado.")


@app.command("app")
def iniciar_app(
    pasta: Path = typer.Option(Path("."), "--pasta", help="Pasta do projeto AutoVagas."),
    port: int = typer.Option(8765, "--port", help="Porta do servidor."),
    no_open: bool = typer.Option(False, "--no-open", help="Não abre o navegador automaticamente."),
    rede: bool = typer.Option(False, "--rede", help="Liga em 0.0.0.0 com token obrigatório (use apenas em rede confiável ou túnel)."),
    novo_token: bool = typer.Option(False, "--novo-token", help="Regenera o token de acesso em rede."),
) -> None:
    """Inicia a interface web do AutoVagas (127.0.0.1 por padrão, ou 0.0.0.0 com --rede)."""
    destino = f"http://0.0.0.0:{port}/" if rede else f"http://127.0.0.1:{port}/"
    typer.echo(f"AutoVagas App disponível em {destino} (Ctrl+C para encerrar)")
    servir_app(pasta_base=pasta, port=port, abrir=not no_open, rede=rede, novo_token=novo_token)


@app.command()
def demo(
    pasta: Path = typer.Option(Path("demo"), "--pasta", help="Pasta para criar a demonstração fictícia."),
    force: bool = typer.Option(False, "--force", help="Sobrescreve dados de demonstração existentes."),
) -> None:
    """Cria uma pasta de demonstração com ~25 vagas fictícias e currículos gerados pelo LLM falso."""
    try:
        destino, qtd = criar_demo(pasta=pasta, force=force)
    except FileExistsError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Demonstração criada em: {destino} ({qtd} vagas fictícias).")
    typer.echo(f'Para abrir no app: autovagas app --pasta "{destino}"')


if __name__ == "__main__":
    app()
