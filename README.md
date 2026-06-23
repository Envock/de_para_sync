# Atualizar DE PARA de Clientes

Ferramenta com interface gráfica para identificar clientes novos no CAR
(FBL5N) e atualizar automaticamente a base DE PARA de Clientes (Merck & Sigma) e DE PARA
Grupo Clientes.

## Para a equipe (uso do dia a dia)

1. Extraia do SAP os arquivos de contas a receber (FBL5N, com o layout "/BR10BP_DCS") e do cadastro
   de clientes (KNA1).
2. Abra o programa `AtualizarDeParaClientes.exe` (ou rode `python app.py`,
   se tiver Python instalado).
3. Selecione os 4 arquivos:
   - **CAR**: o Excel exportado da FBL5N
   - **KNA1**: o Excel exportado do cadastro de clientes
   - **DE PARA Clientes atual**: o DE PARA Clientes que está em uso hoje
   - **DE PARA Grupo Clientes atual**: o DE PARA Grupo Clientes em uso hoje
4. Escolha a pasta onde os arquivos atualizados devem ser salvos.
5. Clique em **Atualizar DE PARA**.
6. Os dois arquivos atualizados são salvos na pasta escolhida, com a data
   e hora no nome (os arquivos originais nunca são sobrescritos).

A coluna **Público/Privado** sempre fica em branco para os clientes novos
— ela continua sendo preenchida manualmente, como hoje, consultando o
site da Receita Federal.

Se algum cliente novo não for encontrado na KNA1, ou não tiver CNPJ nem
CPF preenchido, um aviso aparece na tela e no log — o cliente ainda é
adicionado, mas com os dados que faltarem em branco, para revisão manual.

## Regras aplicadas automaticamente

- **Clientes novos** = códigos que aparecem no CAR mas ainda não estão no
  DE PARA Clientes.
- **DOC**: `CNPJ` se a KNA1 tiver Tax Number 1 preenchido; `CPF` se tiver
  Tax Number 2 preenchido; `ERRO` se nenhum dos dois estiver preenchido.
- **CNPJ/CPF**: mantido exatamente como vem da KNA1 (sem completar zeros
  à esquerda).
- **Raíz**: 8 primeiros dígitos do CNPJ/CPF, calculados completando o
  número com zero à esquerda primeiro (zfill 14 para CNPJ, zfill 11 para
  CPF) — para não gerar raízes erradas quando a KNA1 perde o zero inicial.
- **Grupo Cliente / Grupo Cliente Consolidado / Composição**: se a Raíz
  do cliente novo já existir na base, herda o mesmo grupo já usado para
  aquela raiz. Se for uma raiz nova, cria `"Grupo " + Nome do cliente`.

## Para desenvolvedores

### Rodar localmente

```bash
pip install -r requirements.txt
python app.py
```

### Gerar o executável (.exe) para distribuir à equipe

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --name "AtualizarDeParaClientes" app.py
```

O executável fica em `dist/AtualizarDeParaClientes.exe`. Esse arquivo
pode ser copiado para qualquer máquina Windows, sem precisar instalar
Python.

### Estrutura

```
de_para_standalone/
├── app.py                  # Interface gráfica (Tkinter)
├── core/
│   └── de_para_core.py     # Lógica de negócio pura (sem GUI, sem SAP)
├── requirements.txt
└── README.md
```

`core/de_para_core.py` não depende de Tkinter nem de SAP — pode ser
importado tanto por esta ferramenta quanto pelo projeto `sap_auto`,
como uma automação adicional na fila.

### Testar a lógica sem abrir a interface

```python
from core.de_para_core import run_pipeline

result = run_pipeline(
    car_path="CAR.xlsx",
    kna1_path="KNA1.xlsx",
    depara_path="DE_PARA_Clientes.xlsx",
    grupo_path="DE_PARA_Grupo_Clientes.xlsx",
    log=print,
)

print(result.qtd_novos, "clientes novos")
print(result.avisos)
```
