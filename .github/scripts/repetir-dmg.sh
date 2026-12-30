#!/usr/bin/env bash
# Repete a corrida CORRIDA do workflow dmg enquanto o GitHub não lhe der um Mac
# (ver .github/workflows/repetir-dmg.yml). Precisa do gh, com GH_TOKEN.
#
# Sai com 0 se a corrida acabou bem ou se já não é preciso repetir, e com 1 se
# falhou a sério ou se nunca houve um Mac.
set -euo pipefail

: "${GITHUB_REPOSITORY:?}" "${CORRIDA:?}"
TENTATIVAS_MAX="${TENTATIVAS_MAX:-12}"  # 15 min cada uma: cerca de 3 h
INTERVALO_S="${INTERVALO_S:-60}"
API="repos/$GITHUB_REPOSITORY/actions"

# Uma falha de rede de passagem não pode acabar com a espera.
ler() {
  local i
  for i in 1 2 3 4 5; do
    gh api "$@" && return 0
    sleep "$INTERVALO_S"
  done
  echo "::error::O GitHub não respondeu a: gh api $*" >&2
  return 1
}

while true; do
  DADOS="$(ler "$API/runs/$CORRIDA" --jq '[.status, (.conclusion // "-"), .run_attempt, .run_number, .workflow_id, .head_branch] | @tsv')"
  IFS=$'\t' read -r ESTADO FIM TENTATIVA NUMERO WORKFLOW RAMO <<<"$DADOS"

  if [ "$ESTADO" != completed ]; then
    sleep "$INTERVALO_S"
    continue
  fi
  if [ "$FIM" != failure ]; then
    echo "A corrida $NUMERO acabou à tentativa $TENTATIVA: $FIM."
    exit 0
  fi

  # Sem runner e sem passos: o job nunca chegou a um Mac.
  A_SERIO="$(ler "$API/runs/$CORRIDA/jobs?per_page=100" \
    --jq '[.jobs[] | select(.conclusion != "success" and .conclusion != "skipped") | select((.steps | length) > 0 or (.runner_name // "") != "")] | length')"
  if [ "$A_SERIO" != 0 ]; then
    echo "::error::A corrida $NUMERO falhou num Mac, não por falta dele: vê o registo dela."
    exit 1
  fi

  # Uma corrida mais nova no mesmo ramo já trata disto; repetir esta cancelava-a.
  NOVAS="$(ler -X GET "$API/workflows/$WORKFLOW/runs" -f branch="$RAMO" -F per_page=20 \
    --jq "[.workflow_runs[] | select(.run_number > $NUMERO)] | length")"
  if [ "$NOVAS" != 0 ]; then
    echo "Há uma corrida mais nova em $RAMO: a $NUMERO não se repete."
    exit 0
  fi

  if [ "$TENTATIVA" -ge "$TENTATIVAS_MAX" ]; then
    echo "::error::Não houve um Mac livre em $TENTATIVA tentativas: lança o dmg mais tarde ou constrói-o no teu Mac (docs/app-mac.md)."
    exit 1
  fi

  echo "Sem Mac livre à tentativa $TENTATIVA de $TENTATIVAS_MAX: a repetir."
  ler -X POST "$API/runs/$CORRIDA/rerun-failed-jobs" >/dev/null
  sleep "$INTERVALO_S"
done
