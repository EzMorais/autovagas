"""Persistência em SQLite (dados/autovagas.db) e import/export CSV."""

from __future__ import annotations

from contextlib import contextmanager
import csv
import sqlite3
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

from autovagas.utils import normalizar_texto, normalizar_url
from autovagas.vagas import STATUS_VALIDOS, Vaga

COLUNAS_CSV = [
    "id",
    "empresa",
    "titulo",
    "cidade",
    "modalidade",
    "link",
    "fonte",
    "descricao",
    "data_publicacao",
    "status",
    "observacao",
    "curriculo_html",
    "curriculo_pdf",
    "criado_em",
    "atualizado_em",
]


class RepositorioVagas:
    """Camada de acesso ao banco SQLite de vagas."""

    def __init__(self, db_path: Path = Path("dados/autovagas.db")) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._inicializar()

    @contextmanager
    def _conectar(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _inicializar(self) -> None:
        with self._conectar() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vagas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    empresa TEXT NOT NULL,
                    titulo TEXT NOT NULL,
                    cidade TEXT NOT NULL DEFAULT '',
                    modalidade TEXT NOT NULL DEFAULT '',
                    link TEXT NOT NULL DEFAULT '',
                    fonte TEXT NOT NULL DEFAULT 'manual',
                    descricao TEXT NOT NULL DEFAULT '',
                    data_publicacao TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'NOVA',
                    observacao TEXT NOT NULL DEFAULT '',
                    curriculo_html TEXT NOT NULL DEFAULT '',
                    curriculo_pdf TEXT NOT NULL DEFAULT '',
                    curriculo_json TEXT NOT NULL DEFAULT '',
                    auditoria_json TEXT NOT NULL DEFAULT '',
                    criado_em TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
                """
            )
            colunas_existentes = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(vagas)").fetchall()
            }
            for col in ("curriculo_json", "auditoria_json"):
                if col not in colunas_existentes:
                    conn.execute(f"ALTER TABLE vagas ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS execucoes_pipeline (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    origem TEXT NOT NULL DEFAULT 'manual',
                    inicio_em TEXT NOT NULL,
                    fim_em TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'RODANDO',
                    buscadas INTEGER NOT NULL DEFAULT 0,
                    novas_salvas INTEGER NOT NULL DEFAULT 0,
                    prontas INTEGER NOT NULL DEFAULT 0,
                    puladas INTEGER NOT NULL DEFAULT 0,
                    pendentes INTEGER NOT NULL DEFAULT 0,
                    pendentes_revisao INTEGER NOT NULL DEFAULT 0,
                    erro TEXT NOT NULL DEFAULT '',
                    resumo_texto TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agendador_estado (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    pausado INTEGER NOT NULL DEFAULT 0,
                    ultima_execucao_em TEXT NOT NULL DEFAULT '',
                    proxima_execucao_em TEXT NOT NULL DEFAULT '',
                    ultimo_status TEXT NOT NULL DEFAULT '',
                    ultimo_erro TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO agendador_estado (id, pausado) VALUES (1, 0)
                """
            )

    @staticmethod
    def _row_para_vaga(row: sqlite3.Row) -> Vaga:
        return Vaga(
            id=row["id"],
            empresa=row["empresa"],
            titulo=row["titulo"],
            cidade=row["cidade"],
            modalidade=row["modalidade"],
            link=row["link"],
            fonte=row["fonte"],
            descricao=row["descricao"],
            data_publicacao=row["data_publicacao"] or None,
            status=row["status"],
            observacao=row["observacao"],
            curriculo_html=row["curriculo_html"],
            curriculo_pdf=row["curriculo_pdf"],
            curriculo_json=row["curriculo_json"] if "curriculo_json" in row.keys() else "",
            auditoria_json=row["auditoria_json"] if "auditoria_json" in row.keys() else "",
            criado_em=row["criado_em"],
            atualizado_em=row["atualizado_em"],
        )

    def adicionar(self, vaga: Vaga) -> Vaga:
        """Insere uma nova vaga e retorna a instância com ID atribuído."""
        agora = datetime.now().isoformat(timespec="seconds")
        data_str = vaga.data_publicacao.isoformat() if vaga.data_publicacao else ""
        with self._conectar() as conn:
            cur = conn.execute(
                """
                INSERT INTO vagas (
                    empresa, titulo, cidade, modalidade, link, fonte, descricao,
                    data_publicacao, status, observacao, curriculo_html, curriculo_pdf,
                    curriculo_json, auditoria_json, criado_em, atualizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vaga.empresa,
                    vaga.titulo,
                    vaga.cidade,
                    vaga.modalidade,
                    vaga.link,
                    vaga.fonte,
                    vaga.descricao,
                    data_str,
                    vaga.status,
                    vaga.observacao,
                    vaga.curriculo_html,
                    vaga.curriculo_pdf,
                    vaga.curriculo_json,
                    vaga.auditoria_json,
                    vaga.criado_em or agora,
                    vaga.atualizado_em or agora,
                ),
            )
            vaga_id = cur.lastrowid
        return self.obter(int(vaga_id))  # type: ignore[return-value]

    def obter(self, vaga_id: int) -> Vaga | None:
        """Busca uma vaga pelo ID."""
        with self._conectar() as conn:
            row = conn.execute("SELECT * FROM vagas WHERE id = ?", (vaga_id,)).fetchone()
        return self._row_para_vaga(row) if row else None

    def listar(self, status: str | None = None) -> list[Vaga]:
        """Lista todas as vagas ou filtra por status."""
        with self._conectar() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM vagas WHERE status = ? ORDER BY id DESC",
                    (status.upper(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM vagas ORDER BY id DESC").fetchall()
        return [self._row_para_vaga(r) for r in rows]

    def atualizar_status(
        self,
        vaga_id: int,
        status: str,
        observacao: str | None = None,
        curriculo_html: str | None = None,
        curriculo_pdf: str | None = None,
        curriculo_json: str | None = None,
        auditoria_json: str | None = None,
    ) -> Vaga:
        """Atualiza status e metadados opcionais de uma vaga."""
        status_norm = status.strip().upper()
        if status_norm not in STATUS_VALIDOS:
            raise ValueError(f"Status inválido '{status}'. Válidos: {', '.join(STATUS_VALIDOS)}")

        atual = self.obter(vaga_id)
        if atual is None:
            raise KeyError(f"Vaga #{vaga_id} não encontrada.")

        agora = datetime.now().isoformat(timespec="seconds")
        nova_obs = atual.observacao if observacao is None else observacao
        novo_html = atual.curriculo_html if curriculo_html is None else curriculo_html
        novo_pdf = atual.curriculo_pdf if curriculo_pdf is None else curriculo_pdf
        novo_cjson = atual.curriculo_json if curriculo_json is None else curriculo_json
        novo_ajson = atual.auditoria_json if auditoria_json is None else auditoria_json

        with self._conectar() as conn:
            conn.execute(
                """
                UPDATE vagas
                SET status = ?, observacao = ?, curriculo_html = ?, curriculo_pdf = ?,
                    curriculo_json = ?, auditoria_json = ?, atualizado_em = ?
                WHERE id = ?
                """,
                (status_norm, nova_obs, novo_html, novo_pdf, novo_cjson, novo_ajson, agora, vaga_id),
            )
        return self.obter(vaga_id)  # type: ignore[return-value]

    def atualizar_vaga(
        self,
        vaga_id: int,
        *,
        empresa: str,
        titulo: str,
        cidade: str = "",
        modalidade: str = "",
        link: str = "",
        fonte: str = "manual",
        descricao: str = "",
        data_publicacao: str | None = None,
        status: str | None = None,
        observacao: str | None = None,
    ) -> Vaga:
        """Atualiza os campos editáveis de uma vaga existente."""
        atual = self.obter(vaga_id)
        if atual is None:
            raise KeyError(f"Vaga #{vaga_id} não encontrada.")

        validada = Vaga(
            id=vaga_id,
            empresa=empresa.strip(),
            titulo=titulo.strip(),
            cidade=cidade.strip(),
            modalidade=modalidade.strip(),
            link=link.strip(),
            fonte=fonte.strip() or "manual",
            descricao=descricao.strip(),
            data_publicacao=data_publicacao or None,
            status=status or atual.status,
            observacao=atual.observacao if observacao is None else observacao,
        )
        if status is not None and status.strip().upper() not in STATUS_VALIDOS:
            raise ValueError(f"Status inválido '{status}'. Válidos: {', '.join(STATUS_VALIDOS)}")

        agora = datetime.now().isoformat(timespec="seconds")
        data_str = validada.data_publicacao.isoformat() if validada.data_publicacao else ""
        with self._conectar() as conn:
            conn.execute(
                """
                UPDATE vagas
                SET empresa = ?, titulo = ?, cidade = ?, modalidade = ?, link = ?,
                    fonte = ?, descricao = ?, data_publicacao = ?, status = ?,
                    observacao = ?, atualizado_em = ?
                WHERE id = ?
                """,
                (
                    validada.empresa,
                    validada.titulo,
                    validada.cidade,
                    validada.modalidade,
                    validada.link,
                    validada.fonte,
                    validada.descricao,
                    data_str,
                    validada.status,
                    validada.observacao,
                    agora,
                    vaga_id,
                ),
            )
        return self.obter(vaga_id)  # type: ignore[return-value]

    def excluir(self, vaga_id: int) -> bool:
        """Remove uma vaga pelo ID."""
        with self._conectar() as conn:
            cur = conn.execute("DELETE FROM vagas WHERE id = ?", (vaga_id,))
        return cur.rowcount > 0

    def existe_duplicata(self, vaga: Vaga) -> bool:
        """Verifica se já existe vaga com mesmo link ou mesma (empresa, título, cidade)."""
        existentes = self.listar()
        link_novo = normalizar_url(vaga.link)
        chave_nova = (
            normalizar_texto(vaga.empresa),
            normalizar_texto(vaga.titulo),
            normalizar_texto(vaga.cidade),
        )
        for item in existentes:
            if vaga.id is not None and item.id == vaga.id:
                continue
            if link_novo and normalizar_url(item.link) == link_novo:
                return True
            chave_item = (
                normalizar_texto(item.empresa),
                normalizar_texto(item.titulo),
                normalizar_texto(item.cidade),
            )
            if chave_item == chave_nova and any(chave_nova):
                return True
        return False

    def contar_envios_hoje(self) -> int:
        """Conta quantas vagas foram marcadas como PRONTA ou ENVIADA hoje."""
        hoje = datetime.now().date().isoformat()
        with self._conectar() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total FROM vagas
                WHERE status IN ('PRONTA', 'ENVIADA') AND atualizado_em LIKE ?
                """,
                (f"{hoje}%",),
            ).fetchone()
        return int(row["total"]) if row else 0

    def importar_csv(self, caminho: Path, delimitador: str | None = None) -> int:
        """Importa vagas de um CSV (detectando ';' ou ',') evitando duplicatas."""
        texto = caminho.read_text(encoding="utf-8-sig")
        if not texto.strip():
            return 0
        if delimitador is None:
            primeira_linha = texto.splitlines()[0]
            delimitador = ";" if primeira_linha.count(";") >= primeira_linha.count(",") else ","

        leitor = csv.DictReader(texto.splitlines(), delimiter=delimitador)
        importadas = 0
        for row in leitor:
            norm = {normalizar_texto(k): (v or "").strip() for k, v in row.items() if k}
            empresa = norm.get("empresa") or ""
            titulo = norm.get("titulo") or norm.get("vaga") or ""
            if not empresa or not titulo:
                continue
            vaga = Vaga(
                empresa=empresa,
                titulo=titulo,
                cidade=norm.get("cidade") or norm.get("local") or "",
                modalidade=norm.get("modalidade") or "",
                link=norm.get("link") or "",
                fonte=norm.get("fonte") or norm.get("plataforma") or "csv",
                descricao=norm.get("descricao") or "",
                data_publicacao=norm.get("data_publicacao") or norm.get("data") or None,
                status=norm.get("status") or "NOVA",
                observacao=norm.get("observacao") or norm.get("obs") or "",
            )
            if self.existe_duplicata(vaga):
                continue
            self.adicionar(vaga)
            importadas += 1
        return importadas

    def contar_por_status(self) -> dict[str, int]:
        """Retorna contagem de vagas por status e total."""
        contagens = {st: 0 for st in STATUS_VALIDOS}
        with self._conectar() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS total FROM vagas GROUP BY status").fetchall()
        for row in rows:
            st = str(row["status"])
            contagens[st] = int(row["total"])
        contagens["TOTAL"] = sum(contagens.values())
        return contagens

    def registrar_execucao_inicio(self, origem: str = "manual", agora_em: str | None = None) -> int:
        """Registra o início de uma execução da pipeline e retorna o ID."""
        agora = agora_em or datetime.now().isoformat(timespec="seconds")
        with self._conectar() as conn:
            cur = conn.execute(
                """
                INSERT INTO execucoes_pipeline (origem, inicio_em, status)
                VALUES (?, ?, 'RODANDO')
                """,
                (origem, agora),
            )
            return int(cur.lastrowid)

    def registrar_execucao_fim(
        self,
        exec_id: int,
        resumo=None,
        erro: str = "",
    ) -> None:
        """Finaliza o registro de execução no histórico."""
        agora = datetime.now().isoformat(timespec="seconds")
        if erro:
            status = "ERRO"
            buscadas = novas = prontas = puladas = pendentes = pendentes_rev = 0
            resumo_texto = erro[:400]
        elif resumo is not None:
            status = "CONCLUIDA"
            buscadas = int(resumo.buscadas)
            novas = int(resumo.novas_salvas)
            prontas = int(resumo.prontas)
            puladas = int(resumo.puladas)
            pendentes = int(resumo.pendentes)
            pendentes_rev = int(resumo.pendentes_revisao)
            resumo_texto = (
                f"buscadas={buscadas}, novas={novas}, prontas={prontas}, "
                f"puladas={puladas}, pendentes={pendentes}, revisao={pendentes_rev}"
            )
        else:
            status = "CONCLUIDA"
            buscadas = novas = prontas = puladas = pendentes = pendentes_rev = 0
            resumo_texto = ""

        with self._conectar() as conn:
            conn.execute(
                """
                UPDATE execucoes_pipeline
                SET fim_em = ?, status = ?, buscadas = ?, novas_salvas = ?,
                    prontas = ?, puladas = ?, pendentes = ?, pendentes_revisao = ?,
                    erro = ?, resumo_texto = ?
                WHERE id = ?
                """,
                (
                    agora,
                    status,
                    buscadas,
                    novas,
                    prontas,
                    puladas,
                    pendentes,
                    pendentes_rev,
                    erro,
                    resumo_texto,
                    exec_id,
                ),
            )

    def listar_execucoes(self, limite: int = 20) -> list[dict]:
        """Lista as execuções recentes da pipeline."""
        with self._conectar() as conn:
            rows = conn.execute(
                "SELECT * FROM execucoes_pipeline ORDER BY id DESC LIMIT ?",
                (limite,),
            ).fetchall()
        return [dict(r) for r in rows]

    def contar_execucoes_agendador_hoje(self, hoje: date | None = None) -> int:
        """Conta quantas execuções iniciadas pelo agendador ocorreram na data."""
        ref = (hoje or datetime.now().date()).isoformat()
        with self._conectar() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total FROM execucoes_pipeline
                WHERE origem = 'agendador' AND inicio_em LIKE ? AND status != 'ERRO'
                """,
                (f"{ref}%",),
            ).fetchone()
        return int(row["total"]) if row else 0

    def obter_estado_agendador(self) -> dict:
        """Retorna o estado persistido do agendador interno."""
        with self._conectar() as conn:
            row = conn.execute("SELECT * FROM agendador_estado WHERE id = 1").fetchone()
        if not row:
            return {
                "pausado": False,
                "ultima_execucao_em": "",
                "proxima_execucao_em": "",
                "ultimo_status": "",
                "ultimo_erro": "",
            }
        dados = dict(row)
        dados["pausado"] = bool(dados.get("pausado", 0))
        return dados

    def atualizar_estado_agendador(
        self,
        *,
        pausado: bool | None = None,
        ultima_execucao_em: str | None = None,
        proxima_execucao_em: str | None = None,
        ultimo_status: str | None = None,
        ultimo_erro: str | None = None,
    ) -> dict:
        """Atualiza campos do estado do agendador no SQLite."""
        atual = self.obter_estado_agendador()
        novo_pausado = int(atual["pausado"] if pausado is None else pausado)
        nova_ult = atual["ultima_execucao_em"] if ultima_execucao_em is None else ultima_execucao_em
        nova_prox = atual["proxima_execucao_em"] if proxima_execucao_em is None else proxima_execucao_em
        novo_st = atual["ultimo_status"] if ultimo_status is None else ultimo_status
        novo_err = atual["ultimo_erro"] if ultimo_erro is None else ultimo_erro
        with self._conectar() as conn:
            conn.execute(
                """
                UPDATE agendador_estado
                SET pausado = ?, ultima_execucao_em = ?, proxima_execucao_em = ?,
                    ultimo_status = ?, ultimo_erro = ?
                WHERE id = 1
                """,
                (novo_pausado, nova_ult, nova_prox, novo_st, novo_err),
            )
        return self.obter_estado_agendador()

    def exportar_csv(self, caminho: Path, delimitador: str = ";") -> Path:
        """Exporta todas as vagas para CSV com BOM UTF-8."""
        caminho.parent.mkdir(parents=True, exist_ok=True)
        vagas = self.listar()
        with caminho.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUNAS_CSV, delimiter=delimitador)
            writer.writeheader()
            for v in vagas:
                writer.writerow(
                    {
                        "id": v.id or "",
                        "empresa": v.empresa,
                        "titulo": v.titulo,
                        "cidade": v.cidade,
                        "modalidade": v.modalidade,
                        "link": v.link,
                        "fonte": v.fonte,
                        "descricao": v.descricao,
                        "data_publicacao": v.data_publicacao.isoformat() if v.data_publicacao else "",
                        "status": v.status,
                        "observacao": v.observacao,
                        "curriculo_html": v.curriculo_html,
                        "curriculo_pdf": v.curriculo_pdf,
                        "criado_em": v.criado_em,
                        "atualizado_em": v.atualizado_em,
                    }
                )
        return caminho
