"""
de_para_core.py

Logica pura (sem SAP, sem Tkinter) para atualizar a base DE PARA de clientes
a partir do CAR (FBL5N) e do cadastro KNA1.

Pode ser importado tanto pela ferramenta standalone (Tkinter) quanto pelo
projeto sap_auto, como uma automacao na fila.

Regras de negocio (confirmadas com o usuario):
- Novos clientes = estao no CAR (coluna Account) mas nao estao no DE PARA
  atual (coluna Customer).
- DOC: se Tax Number 1 (CNPJ) preenchido -> "CNPJ"; senao, se Tax Number 2
  (CPF) preenchido -> "CPF"; senao -> "ERRO" (log de alerta, nao trava).
- Aceita CNPJ/CPF com menos digitos que o padrao (zero a esquerda omitido
  na KNA1). Para CALCULO da Raiz, completa com zfill(14) para CNPJ e
  zfill(11) para CPF antes de pegar os 8 primeiros digitos.
- A coluna CNPJ/CPF no arquivo final mantem o valor CRU como veio da KNA1
  (sem zfill), conforme decisao do usuario.
- Raiz = 8 primeiros digitos do valor com zfill aplicado.
- Publico/Privado: sempre fica em branco para clientes novos (preenchido
  manualmente depois, fora do escopo desta automacao).
- Grupo Cliente / Grupo Cliente Consolidado / Composicao Grupo Cliente:
    - Se a Raiz ja existir no DE PARA atual -> herda o Grupo Cliente
      Consolidado e a Composicao Grupo Cliente ja usados por aquela raiz
      (lookup direto por raiz, sem comparacao de nomes).
    - Se a Raiz for nova -> cria "Grupo " + Nome do cliente, tanto para
      o Grupo Cliente quanto para a Composicao.
- Pessoa fisica (CPF) sempre cria grupo proprio: "Grupo " + Nome.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import pandas as pd


# --------------------------------------------------------------------------
# Configuracao de colunas esperadas (facilita ajuste caso o layout SAP mude)
# --------------------------------------------------------------------------

CAR_CUSTOMER_COL = "Account"

# Merck KNA1 — nomes descritivos exportados pelo SE16 Merck
KNA1_CUSTOMER_COL = "Customer"
KNA1_NAME_COL = "Name"
KNA1_REGION_COL = "Region"
KNA1_CNPJ_COL = "Tax Number 1"
KNA1_CPF_COL = "Tax Number 2"

# Sigma KNA1 — nomes tecnicos SAP exportados pelo SE16 Sigma
KNA1_SIGMA_CUSTOMER_COL = "KUNNR"
KNA1_SIGMA_NAME_COL = "NAME1"
KNA1_SIGMA_REGION_COL = "REGIO"
KNA1_SIGMA_CNPJ_COL = "STCD1"
KNA1_SIGMA_CPF_COL = "STCD2"

# Sigma KNA1 — nomes descritivos SAP exportados pelo SE16 Sigma
KNA1_SIGMA_CUSTOMER_COL_Desc = "Customer"
KNA1_SIGMA_NAME_COL_Desc = "Name"
KNA1_SIGMA_REGION_COL_Desc = "Region"
KNA1_SIGMA_CNPJ_COL_Desc = "Tax Number 1"
KNA1_SIGMA_CPF_COL_Desc = "Tax Number 2"

# Mapeamento de nomes tecnicos para descritivos (valido para Merck e Sigma)
KNA1_TECHNICAL_TO_DESCRIPTIVE = {
    KNA1_SIGMA_CUSTOMER_COL: KNA1_CUSTOMER_COL,  # KUNNR -> Customer
    KNA1_SIGMA_NAME_COL:     KNA1_NAME_COL,       # NAME1 -> Name
    KNA1_SIGMA_REGION_COL:   KNA1_REGION_COL,     # REGIO -> Region
    KNA1_SIGMA_CNPJ_COL:     KNA1_CNPJ_COL,       # STCD1 -> Tax Number 1
    KNA1_SIGMA_CPF_COL:      KNA1_CPF_COL,        # STCD2 -> Tax Number 2
}

# Merck DE PARA Clientes
DEPARA_CUSTOMER_COL = "Customer"
DEPARA_NAME_COL = "Name 1"
DEPARA_UF_COL = "UF"
DEPARA_GRUPO_COL = "Grupo Cliente"
DEPARA_DOC_COL = "DOC"
DEPARA_DOC_NUM_COL = "CNPJ/CPF"
DEPARA_RAIZ_COL = "Raíz"
DEPARA_PUBPRIV_COL = "Público/Privado"

# Merck DE PARA Grupo Clientes
GRUPO_CUSTOMER_COL = "Customer"
GRUPO_NAME_COL = "Name 1"
GRUPO_UF_COL = "UF"
GRUPO_CONSOLIDADO_COL = "Grupo Cliente Consolidado"
GRUPO_DOC_COL = "DOC"
GRUPO_DOC_NUM_COL = "CNPJ/CPF"
GRUPO_RAIZ_COL = "Raíz"
GRUPO_PUBPRIV_COL = "Público/Privado"
GRUPO_COMPOSICAO_COL = "Composição Grupo Cliente"

# Sigma DE PARA Clientes — sem "Consolidado" e sem "Composicao"
SIGMA_GRUPO_COL = "Grupo Cliente"

DEPARA_CLIENTES_COLUMNS = [
    DEPARA_CUSTOMER_COL,
    DEPARA_NAME_COL,
    DEPARA_UF_COL,
    DEPARA_GRUPO_COL,
    DEPARA_DOC_COL,
    DEPARA_DOC_NUM_COL,
    DEPARA_RAIZ_COL,
    DEPARA_PUBPRIV_COL,
]

DEPARA_GRUPO_COLUMNS = [
    GRUPO_CUSTOMER_COL,
    GRUPO_NAME_COL,
    GRUPO_UF_COL,
    GRUPO_CONSOLIDADO_COL,
    GRUPO_DOC_COL,
    GRUPO_DOC_NUM_COL,
    GRUPO_RAIZ_COL,
    GRUPO_PUBPRIV_COL,
    GRUPO_COMPOSICAO_COL,
]

DEPARA_SIGMA_CLIENTES_COLUMNS = [
    DEPARA_CUSTOMER_COL,
    DEPARA_NAME_COL,
    DEPARA_UF_COL,
    SIGMA_GRUPO_COL,
    DEPARA_DOC_COL,
    DEPARA_DOC_NUM_COL,
    DEPARA_RAIZ_COL,
    DEPARA_PUBPRIV_COL,
]


class DeParaCoreError(RuntimeError):
    """Erro de negocio/validacao no pipeline do DE PARA."""


LoggerFn = Callable[[str], None]


def _default_logger(_msg: str) -> None:
    pass


@dataclass
class PipelineResult:
    """Resultado completo da execucao do pipeline."""

    depara_atualizado: pd.DataFrame
    grupo_atualizado: Optional[pd.DataFrame]  # None para Sigma (sem arquivo separado)
    novos_clientes: pd.DataFrame
    avisos: list[str] = field(default_factory=list)

    @property
    def qtd_novos(self) -> int:
        return len(self.novos_clientes)


# --------------------------------------------------------------------------
# Leitura / normalizacao dos arquivos
# --------------------------------------------------------------------------

def _normalize_kna1_to_descriptive(df: pd.DataFrame, file_name: str) -> pd.DataFrame:
    """
    Aceita KNA1 com nomes tecnicos (KUNNR, NAME1, REGIO, STCD1, STCD2) ou
    descritivos (Customer, Name, Region, Tax Number 1, Tax Number 2) e normaliza
    para os nomes descritivos, que sao usados pelo restante do pipeline.
    """
    descriptive = [KNA1_CUSTOMER_COL, KNA1_NAME_COL, KNA1_REGION_COL, KNA1_CNPJ_COL, KNA1_CPF_COL]
    technical   = [KNA1_SIGMA_CUSTOMER_COL, KNA1_SIGMA_NAME_COL, KNA1_SIGMA_REGION_COL,
                   KNA1_SIGMA_CNPJ_COL, KNA1_SIGMA_CPF_COL]

    if all(c in df.columns for c in descriptive):
        return df
    if all(c in df.columns for c in technical):
        return df.rename(columns=KNA1_TECHNICAL_TO_DESCRIPTIVE)

    raise DeParaCoreError(
        f"Colunas ausentes na KNA1 '{file_name}'. "
        f"Esperado nomes descritivos {descriptive} ou tecnicos {technical}. "
        f"Colunas disponiveis: {list(df.columns)}"
    )


def _read_excel_safely(path: Path, header: int = 0) -> pd.DataFrame:
    if not path.exists():
        raise DeParaCoreError(f"Arquivo nao encontrado: {path}")
    try:
        return pd.read_excel(path, header=header, dtype=str)
    except Exception as error:  # noqa: BLE001
        raise DeParaCoreError(f"Falha ao ler '{path.name}': {error}") from error


def _find_header_row(
    path: Path,
    expected_columns: tuple[str, ...],
    max_scan_rows: int = 15,
) -> int:
    """
    Detecta automaticamente em qual linha esta o cabecalho real,
    pulando metadados do SAP (comuns no CAR e na KNA1, ex.: "Table:",
    "Displayed Fields:", etc.).

    Procura pela primeira linha que contenha pelo menos uma das colunas
    esperadas (ex.: "Customer" ou "Account") em vez de apenas contar
    celulas preenchidas, ja que linhas de metadados do SAP tambem podem
    ter varias celulas nao-nulas.
    """
    raw = pd.read_excel(path, header=None, dtype=str, nrows=max_scan_rows)
    expected_lower = {c.lower() for c in expected_columns}
    for i in range(len(raw)):
        row_values = {str(v).strip().lower() for v in raw.iloc[i] if pd.notna(v)}
        if row_values & expected_lower:
            return i
    raise DeParaCoreError(
        f"Nao foi possivel localizar a linha de cabecalho em '{path.name}'. "
        f"Esperava encontrar alguma das colunas {list(expected_columns)} "
        f"nas primeiras {max_scan_rows} linhas."
    )


def load_car(car_path: Path) -> pd.DataFrame:
    header_row = _find_header_row(car_path, expected_columns=(CAR_CUSTOMER_COL,))
    df = _read_excel_safely(car_path, header=header_row)
    if CAR_CUSTOMER_COL not in df.columns:
        raise DeParaCoreError(
            f"Coluna '{CAR_CUSTOMER_COL}' nao encontrada no CAR. "
            f"Colunas disponiveis: {list(df.columns)}"
        )
    df = df.dropna(subset=[CAR_CUSTOMER_COL]).copy()
    df[CAR_CUSTOMER_COL] = df[CAR_CUSTOMER_COL].str.strip()
    return df


def load_kna1(kna1_path: Path) -> pd.DataFrame:
    header_row = _find_header_row(
        kna1_path, expected_columns=(KNA1_CUSTOMER_COL, KNA1_SIGMA_CUSTOMER_COL)
    )
    df = _read_excel_safely(kna1_path, header=header_row)
    df = _normalize_kna1_to_descriptive(df, kna1_path.name)
    df = df.dropna(subset=[KNA1_CUSTOMER_COL]).copy()
    df[KNA1_CUSTOMER_COL] = df[KNA1_CUSTOMER_COL].str.strip()
    return df


def load_depara_clientes(depara_path: Path) -> pd.DataFrame:
    df = _read_excel_safely(depara_path, header=0)
    missing = [c for c in DEPARA_CLIENTES_COLUMNS if c not in df.columns]
    if missing:
        raise DeParaCoreError(
            f"Colunas ausentes no DE PARA Clientes: {missing}. "
            f"Colunas disponiveis: {list(df.columns)}"
        )
    df = df.copy()
    df[DEPARA_CUSTOMER_COL] = df[DEPARA_CUSTOMER_COL].astype(str).str.strip()
    return df


def load_depara_grupo(grupo_path: Path) -> pd.DataFrame:
    df = _read_excel_safely(grupo_path, header=0)
    missing = [c for c in DEPARA_GRUPO_COLUMNS if c not in df.columns]
    if missing:
        raise DeParaCoreError(
            f"Colunas ausentes no DE PARA Grupo Clientes: {missing}. "
            f"Colunas disponiveis: {list(df.columns)}"
        )
    df = df.copy()
    df[GRUPO_CUSTOMER_COL] = df[GRUPO_CUSTOMER_COL].astype(str).str.strip()
    return df


def load_kna1_sigma(kna1_path: Path) -> pd.DataFrame:
    """
    Carrega a KNA1 Sigma aceitando nomes tecnicos (KUNNR, NAME1, REGIO, STCD1, STCD2)
    ou descritivos (Customer, Name, Region, Tax Number 1, Tax Number 2) e normaliza
    para os nomes descritivos, permitindo que o restante do pipeline seja compartilhado.
    """
    header_row = _find_header_row(
        kna1_path, expected_columns=(KNA1_SIGMA_CUSTOMER_COL, KNA1_CUSTOMER_COL)
    )
    df = _read_excel_safely(kna1_path, header=header_row)
    df = _normalize_kna1_to_descriptive(df, kna1_path.name)
    df = df.dropna(subset=[KNA1_CUSTOMER_COL]).copy()
    df[KNA1_CUSTOMER_COL] = df[KNA1_CUSTOMER_COL].str.strip()
    return df


def load_depara_clientes_sigma(depara_path: Path) -> pd.DataFrame:
    df = _read_excel_safely(depara_path, header=0)
    missing = [c for c in DEPARA_SIGMA_CLIENTES_COLUMNS if c not in df.columns]
    if missing:
        raise DeParaCoreError(
            f"Colunas ausentes no DE PARA Clientes Sigma: {missing}. "
            f"Colunas disponiveis: {list(df.columns)}"
        )
    df = df.copy()
    df[DEPARA_CUSTOMER_COL] = df[DEPARA_CUSTOMER_COL].astype(str).str.strip()
    return df


# --------------------------------------------------------------------------
# Passo 1: identificar clientes novos
# --------------------------------------------------------------------------

def find_new_customers(car_df: pd.DataFrame, depara_df: pd.DataFrame) -> pd.DataFrame:
    """
    Retorna um DataFrame de uma coluna (Customer) com os codigos de cliente
    que estao no CAR mas ainda nao estao no DE PARA atual.
    """
    car_customers = set(car_df[CAR_CUSTOMER_COL].unique())
    depara_customers = set(depara_df[DEPARA_CUSTOMER_COL].unique())
    novos_codigos = sorted(car_customers - depara_customers)
    return pd.DataFrame({DEPARA_CUSTOMER_COL: novos_codigos})


# --------------------------------------------------------------------------
# Passo 2: enriquecer com dados da KNA1
# --------------------------------------------------------------------------

def enrich_with_kna1(
    novos_df: pd.DataFrame,
    kna1_df: pd.DataFrame,
    avisos: list[str],
) -> pd.DataFrame:
    """
    Faz o merge dos codigos de cliente novos com a KNA1 para trazer
    Name, Region, Tax Number 1 (CNPJ) e Tax Number 2 (CPF).
    Clientes novos que nao forem encontrados na KNA1 geram aviso e
    ficam com campos vazios (nao sao descartados).
    """
    kna1_subset = kna1_df[
        [KNA1_CUSTOMER_COL, KNA1_NAME_COL, KNA1_REGION_COL, KNA1_CNPJ_COL, KNA1_CPF_COL]
    ].drop_duplicates(subset=[KNA1_CUSTOMER_COL])

    merged = novos_df.merge(
        kna1_subset,
        left_on=DEPARA_CUSTOMER_COL,
        right_on=KNA1_CUSTOMER_COL,
        how="left",
    )

    nao_encontrados = merged[merged[KNA1_NAME_COL].isna()][DEPARA_CUSTOMER_COL].tolist()
    if nao_encontrados:
        avisos.append(
            f"{len(nao_encontrados)} cliente(s) novo(s) do CAR nao foram encontrados na "
            f"KNA1 e ficarao com dados incompletos: {', '.join(nao_encontrados)}"
        )

    return merged


# --------------------------------------------------------------------------
# Passo 3: derivar DOC, CNPJ/CPF (cru), Raiz
# --------------------------------------------------------------------------

def _safe_str(value) -> str:
    """Converte valores possivelmente NaN/None/float para string segura."""
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    return str(value).strip()


def _derive_doc_and_raiz(row: pd.Series, avisos: list[str]) -> pd.Series:
    cnpj_raw = _safe_str(row.get(KNA1_CNPJ_COL))
    cpf_raw = _safe_str(row.get(KNA1_CPF_COL))
    customer = row.get(DEPARA_CUSTOMER_COL, "?")

    has_cnpj = bool(cnpj_raw)
    has_cpf = bool(cpf_raw)

    if has_cnpj and has_cpf:
        avisos.append(
            f"Cliente {customer}: possui Tax Number 1 (CNPJ) E Tax Number 2 (CPF) "
            f"preenchidos na KNA1. Priorizando CNPJ; revisar manualmente."
        )

    if has_cnpj:
        doc_type = "CNPJ"
        doc_num_raw = cnpj_raw
        doc_num_padded = cnpj_raw.zfill(14)
    elif has_cpf:
        doc_type = "CPF"
        doc_num_raw = cpf_raw
        doc_num_padded = cpf_raw.zfill(11)
    else:
        doc_type = "ERRO"
        doc_num_raw = ""
        doc_num_padded = ""
        avisos.append(
            f"Cliente {customer}: nao possui CNPJ nem CPF preenchido na KNA1 "
            f"(Tax Number 1 e Tax Number 2 vazios). Marcado como DOC=ERRO."
        )

    raiz = doc_num_padded[:8] if doc_num_padded else ""

    return pd.Series(
        {
            DEPARA_DOC_COL: doc_type,
            DEPARA_DOC_NUM_COL: doc_num_raw,  # mantem valor cru, sem zfill
            DEPARA_RAIZ_COL: raiz,
        }
    )


def derive_doc_fields(novos_df: pd.DataFrame, avisos: list[str]) -> pd.DataFrame:
    derived = novos_df.apply(lambda row: _derive_doc_and_raiz(row, avisos), axis=1)
    return pd.concat([novos_df, derived], axis=1)


# --------------------------------------------------------------------------
# Passo 4: resolver Grupo Cliente / Grupo Consolidado / Composicao por Raiz
# --------------------------------------------------------------------------

def _build_raiz_lookup(grupo_atual_df: pd.DataFrame) -> dict[str, tuple[str, str]]:
    """
    Mapa Raiz -> (Grupo Cliente Consolidado, Composicao Grupo Cliente)
    a partir do DE PARA Grupo Clientes atual.
    Quando ha mais de um registro para a mesma raiz, usa o primeiro
    (todos devem ser consistentes; raizes sao por definicao do mesmo CNPJ).
    """
    lookup: dict[str, tuple[str, str]] = {}
    for _, row in grupo_atual_df.iterrows():
        raiz = _safe_str(row.get(GRUPO_RAIZ_COL))
        if not raiz or raiz in lookup:
            continue
        consolidado = _safe_str(row.get(GRUPO_CONSOLIDADO_COL))
        composicao = _safe_str(row.get(GRUPO_COMPOSICAO_COL))
        lookup[raiz] = (consolidado, composicao)
    return lookup


def resolve_grupo_fields(
    novos_df: pd.DataFrame,
    grupo_atual_df: pd.DataFrame,
    avisos: list[str],
) -> pd.DataFrame:
    """
    Para cada cliente novo:
    - se a Raiz ja existe no DE PARA Grupo atual -> herda Grupo Cliente
      Consolidado e Composicao Grupo Cliente daquela raiz.
    - se a Raiz e nova -> cria "Grupo " + Nome para ambos os campos.

    Tambem preenche a coluna 'Grupo Cliente' (DE PARA Clientes) com o
    mesmo criterio: herdado por raiz, ou "Grupo " + Nome se for raiz nova.
    """
    raiz_lookup = _build_raiz_lookup(grupo_atual_df)

    grupo_cliente_vals: list[str] = []
    grupo_consolidado_vals: list[str] = []
    composicao_vals: list[str] = []

    for _, row in novos_df.iterrows():
        raiz = _safe_str(row.get(DEPARA_RAIZ_COL))
        nome = _safe_str(row.get(KNA1_NAME_COL)) or _safe_str(row.get(DEPARA_CUSTOMER_COL))
        nome_grupo_novo = f"Grupo {nome}" if nome else f"Grupo {row.get(DEPARA_CUSTOMER_COL)}"

        if raiz and raiz in raiz_lookup:
            consolidado, composicao = raiz_lookup[raiz]
            grupo_cliente_vals.append(consolidado or nome_grupo_novo)
            grupo_consolidado_vals.append(consolidado or nome_grupo_novo)
            composicao_vals.append(composicao or nome_grupo_novo)
        else:
            if raiz:
                # Raiz nova: registra no lookup para que outros clientes
                # novos do MESMO lote, com a mesma raiz, herdem entre si.
                raiz_lookup[raiz] = (nome_grupo_novo, nome_grupo_novo)
            grupo_cliente_vals.append(nome_grupo_novo)
            grupo_consolidado_vals.append(nome_grupo_novo)
            composicao_vals.append(nome_grupo_novo)

    result = novos_df.copy()
    result[DEPARA_GRUPO_COL] = grupo_cliente_vals
    result[GRUPO_CONSOLIDADO_COL] = grupo_consolidado_vals
    result[GRUPO_COMPOSICAO_COL] = composicao_vals
    return result


# --------------------------------------------------------------------------
# Passo 5: montar as linhas finais no formato dos dois arquivos DE PARA
# --------------------------------------------------------------------------

def build_depara_clientes_rows(novos_df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame()
    out[DEPARA_CUSTOMER_COL] = novos_df[DEPARA_CUSTOMER_COL]
    out[DEPARA_NAME_COL] = novos_df[KNA1_NAME_COL]
    out[DEPARA_UF_COL] = novos_df[KNA1_REGION_COL]
    out[DEPARA_GRUPO_COL] = novos_df[DEPARA_GRUPO_COL]
    out[DEPARA_DOC_COL] = novos_df[DEPARA_DOC_COL]
    out[DEPARA_DOC_NUM_COL] = novos_df[DEPARA_DOC_NUM_COL]
    out[DEPARA_RAIZ_COL] = novos_df[DEPARA_RAIZ_COL]
    out[DEPARA_PUBPRIV_COL] = ""  # sempre em branco para clientes novos
    return out[DEPARA_CLIENTES_COLUMNS]


def build_depara_grupo_rows(novos_df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame()
    out[GRUPO_CUSTOMER_COL] = novos_df[DEPARA_CUSTOMER_COL]
    out[GRUPO_NAME_COL] = novos_df[KNA1_NAME_COL]
    out[GRUPO_UF_COL] = novos_df[KNA1_REGION_COL]
    out[GRUPO_CONSOLIDADO_COL] = novos_df[GRUPO_CONSOLIDADO_COL]
    out[GRUPO_DOC_COL] = novos_df[DEPARA_DOC_COL]
    out[GRUPO_DOC_NUM_COL] = novos_df[DEPARA_DOC_NUM_COL]
    out[GRUPO_RAIZ_COL] = novos_df[DEPARA_RAIZ_COL]
    out[GRUPO_PUBPRIV_COL] = ""  # sempre em branco para clientes novos
    out[GRUPO_COMPOSICAO_COL] = novos_df[GRUPO_COMPOSICAO_COL]
    return out[DEPARA_GRUPO_COLUMNS]


# --------------------------------------------------------------------------
# Sigma: resolver Grupo Cliente por Raiz e montar linhas finais
# --------------------------------------------------------------------------

def _build_raiz_lookup_sigma(depara_sigma_df: pd.DataFrame) -> dict[str, str]:
    """Mapa Raiz -> Grupo Cliente a partir do DE PARA Clientes Sigma atual."""
    lookup: dict[str, str] = {}
    for _, row in depara_sigma_df.iterrows():
        raiz = _safe_str(row.get(DEPARA_RAIZ_COL))
        if not raiz or raiz in lookup:
            continue
        lookup[raiz] = _safe_str(row.get(SIGMA_GRUPO_COL))
    return lookup


def resolve_grupo_sigma(
    novos_df: pd.DataFrame,
    depara_sigma_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Para cada cliente novo Sigma:
    - se a Raiz ja existe no DE PARA Sigma atual -> herda o Grupo Cliente.
    - se a Raiz e nova -> cria 'Grupo ' + Nome do cliente.
    """
    raiz_lookup = _build_raiz_lookup_sigma(depara_sigma_df)
    grupo_vals: list[str] = []

    for _, row in novos_df.iterrows():
        raiz = _safe_str(row.get(DEPARA_RAIZ_COL))
        nome = _safe_str(row.get(KNA1_NAME_COL)) or _safe_str(row.get(DEPARA_CUSTOMER_COL))
        nome_grupo_novo = f"Grupo {nome}" if nome else f"Grupo {row.get(DEPARA_CUSTOMER_COL)}"

        if raiz and raiz in raiz_lookup:
            grupo_vals.append(raiz_lookup[raiz] or nome_grupo_novo)
        else:
            if raiz:
                raiz_lookup[raiz] = nome_grupo_novo
            grupo_vals.append(nome_grupo_novo)

    result = novos_df.copy()
    result[SIGMA_GRUPO_COL] = grupo_vals
    return result


def build_depara_clientes_sigma_rows(novos_df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame()
    out[DEPARA_CUSTOMER_COL] = novos_df[DEPARA_CUSTOMER_COL]
    out[DEPARA_NAME_COL] = novos_df[KNA1_NAME_COL]
    out[DEPARA_UF_COL] = novos_df[KNA1_REGION_COL]
    out[SIGMA_GRUPO_COL] = novos_df[SIGMA_GRUPO_COL]
    out[DEPARA_DOC_COL] = novos_df[DEPARA_DOC_COL]
    out[DEPARA_DOC_NUM_COL] = novos_df[DEPARA_DOC_NUM_COL]
    out[DEPARA_RAIZ_COL] = novos_df[DEPARA_RAIZ_COL]
    out[DEPARA_PUBPRIV_COL] = ""
    return out[DEPARA_SIGMA_CLIENTES_COLUMNS]


# --------------------------------------------------------------------------
# Pipeline completo — Sigma
# --------------------------------------------------------------------------

def run_pipeline_sigma(
    car_path: Path | str,
    kna1_path: Path | str,
    depara_path: Path | str,
    log: Optional[LoggerFn] = None,
) -> PipelineResult:
    """
    Pipeline Sigma: sem DE PARA Grupo Clientes e sem coluna Composicao.
      1. Le CAR, KNA1 Sigma, DE PARA Clientes Sigma
      2. Identifica clientes novos
      3. Enriquece com KNA1
      4. Deriva DOC, CNPJ/CPF, Raiz
      5. Resolve Grupo Cliente por Raiz (lookup no proprio DE PARA Sigma)
      6. Monta e concatena as linhas finais
    """
    logger = log or _default_logger
    avisos: list[str] = []

    car_path, kna1_path, depara_path = Path(car_path), Path(kna1_path), Path(depara_path)

    logger(f"Lendo CAR: {car_path.name}")
    car_df = load_car(car_path)

    logger(f"Lendo KNA1 Sigma: {kna1_path.name}")
    kna1_df = load_kna1_sigma(kna1_path)

    logger(f"Lendo DE PARA Clientes Sigma: {depara_path.name}")
    depara_df = load_depara_clientes_sigma(depara_path)

    logger("Identificando clientes novos (CAR vs DE PARA atual)...")
    novos_df = find_new_customers(car_df, depara_df)
    logger(f"  -> {len(novos_df)} cliente(s) novo(s) encontrado(s).")

    if novos_df.empty:
        logger("Nenhum cliente novo. Nada a fazer.")
        return PipelineResult(
            depara_atualizado=depara_df,
            grupo_atualizado=None,
            novos_clientes=novos_df,
            avisos=avisos,
        )

    logger("Enriquecendo com dados da KNA1 Sigma...")
    novos_df = enrich_with_kna1(novos_df, kna1_df, avisos)

    logger("Derivando DOC, CNPJ/CPF e Raiz...")
    novos_df = derive_doc_fields(novos_df, avisos)

    logger("Resolvendo Grupo Cliente por Raiz...")
    novos_df = resolve_grupo_sigma(novos_df, depara_df)

    logger("Montando linhas finais...")
    novas_linhas = build_depara_clientes_sigma_rows(novos_df)

    depara_atualizado = pd.concat([depara_df, novas_linhas], ignore_index=True)

    for aviso in avisos:
        logger(f"AVISO: {aviso}")

    logger(
        f"Concluido. {len(novas_linhas)} cliente(s) adicionado(s). "
        f"{len(avisos)} aviso(s)."
    )

    return PipelineResult(
        depara_atualizado=depara_atualizado,
        grupo_atualizado=None,
        novos_clientes=novas_linhas,
        avisos=avisos,
    )


# --------------------------------------------------------------------------
# Pipeline completo — Merck
# --------------------------------------------------------------------------

def run_pipeline(
    car_path: Path | str,
    kna1_path: Path | str,
    depara_path: Path | str,
    grupo_path: Path | str,
    log: Optional[LoggerFn] = None,
) -> PipelineResult:
    """
    Executa o pipeline completo:
      1. Le CAR, KNA1, DE PARA Clientes, DE PARA Grupo Clientes
      2. Identifica clientes novos (CAR - DE PARA)
      3. Enriquece com dados da KNA1
      4. Deriva DOC, CNPJ/CPF (cru), Raiz
      5. Resolve Grupo Cliente / Consolidado / Composicao por Raiz
      6. Monta as linhas finais e concatena com as bases atuais
    """
    logger = log or _default_logger
    avisos: list[str] = []

    car_path, kna1_path, depara_path, grupo_path = (
        Path(car_path), Path(kna1_path), Path(depara_path), Path(grupo_path)
    )

    logger(f"Lendo CAR: {car_path.name}")
    car_df = load_car(car_path)

    logger(f"Lendo KNA1: {kna1_path.name}")
    kna1_df = load_kna1(kna1_path)

    logger(f"Lendo DE PARA Clientes: {depara_path.name}")
    depara_df = load_depara_clientes(depara_path)

    logger(f"Lendo DE PARA Grupo Clientes: {grupo_path.name}")
    grupo_df = load_depara_grupo(grupo_path)

    logger("Identificando clientes novos (CAR vs DE PARA atual)...")
    novos_df = find_new_customers(car_df, depara_df)
    logger(f"  -> {len(novos_df)} cliente(s) novo(s) encontrado(s).")

    if novos_df.empty:
        logger("Nenhum cliente novo. Nada a fazer.")
        return PipelineResult(
            depara_atualizado=depara_df,
            grupo_atualizado=grupo_df,
            novos_clientes=novos_df,
            avisos=avisos,
        )

    logger("Enriquecendo com dados da KNA1...")
    novos_df = enrich_with_kna1(novos_df, kna1_df, avisos)

    logger("Derivando DOC, CNPJ/CPF e Raiz...")
    novos_df = derive_doc_fields(novos_df, avisos)

    logger("Resolvendo Grupo Cliente / Consolidado / Composicao por Raiz...")
    novos_df = resolve_grupo_fields(novos_df, grupo_df, avisos)

    logger("Montando linhas finais...")
    novas_linhas_clientes = build_depara_clientes_rows(novos_df)
    novas_linhas_grupo = build_depara_grupo_rows(novos_df)

    depara_atualizado = pd.concat([depara_df, novas_linhas_clientes], ignore_index=True)
    grupo_atualizado = pd.concat([grupo_df, novas_linhas_grupo], ignore_index=True)

    for aviso in avisos:
        logger(f"AVISO: {aviso}")

    logger(
        f"Concluido. {len(novas_linhas_clientes)} cliente(s) adicionado(s). "
        f"{len(avisos)} aviso(s)."
    )

    return PipelineResult(
        depara_atualizado=depara_atualizado,
        grupo_atualizado=grupo_atualizado,
        novos_clientes=novas_linhas_clientes,
        avisos=avisos,
    )
