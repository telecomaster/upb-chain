"""
Análisis estadístico y visualización de métricas de UPB-Chain.
Genera reportes sobre throughput, latencia, distribución de TXs y tendencias.
"""
import json
import logging
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import islice, pairwise
from typing import Any, Dict, List, Optional, Tuple

from blockchain.contracts.credential import CredentialState

logger = logging.getLogger("upb_chain.ai.analytics")


@dataclass
class ChainReport:
    generated_at: float = field(default_factory=time.time)
    chain_height: int = 0
    total_transactions: int = 0
    avg_block_time_s: float = 0.0
    throughput_tps: float = 0.0
    tx_type_distribution: dict = field(default_factory=dict)
    top_senders: List[Tuple[str, int]] = field(default_factory=list)
    daily_tx_counts: dict = field(default_factory=dict)
    credential_stats: dict = field(default_factory=dict)
    network_health_score: float = 1.0
    recommendations: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "generated_at": self.generated_at,
            "chain_height": self.chain_height,
            "total_transactions": self.total_transactions,
            "avg_block_time_s": self.avg_block_time_s,
            "throughput_tps": self.throughput_tps,
            "tx_type_distribution": self.tx_type_distribution,
            "top_senders": self.top_senders,
            "daily_tx_counts": self.daily_tx_counts,
            "credential_stats": self.credential_stats,
            "network_health_score": self.network_health_score,
            "recommendations": self.recommendations,
        }


class ChainAnalytics:
    def analyze(self, chain: List[dict], issuers: Optional[Dict[str, str]] = None,
                local_verifications: Optional[int] = None, *,
                credentials: Optional[CredentialState] = None) -> ChainReport:
        """``issuers``: registro dirección -> código de institución (estado del contrato de
        credenciales); ``local_verifications``: consultas de verificación atendidas por ESTE
        nodo desde que arrancó (contador local, no se guarda en la cadena).
        ``credentials``: estado confirmado de la misma rama, para contar las vigentes."""
        if not chain:
            return ChainReport()

        report = ChainReport()

        report.chain_height = len(chain) - 1
        report.total_transactions = sum(len(b.get("transactions", [])) for b in chain)
        report.avg_block_time_s = self._avg_block_time(chain)
        report.throughput_tps = self._compute_tps(chain)
        if issuers is None and credentials is not None:
            issuers = credentials.issuers()
        self._summarize_transactions(report, chain, issuers or {}, local_verifications)
        if credentials is not None:
            report.credential_stats["active"] = credentials.active_count(report.generated_at)
        report.daily_tx_counts = self._daily_counts(chain)
        report.network_health_score = self._health_score(report)
        report.recommendations = self._generate_recommendations(report)

        logger.info(f"Análisis completado: altura={report.chain_height}, TPS={report.throughput_tps:.4f}")
        return report

    # ── Métricas ──────────────────────────────────────────────────────────────

    def _avg_block_time(self, chain: List[dict]) -> float:
        if len(chain) < 2:
            return 0.0
        # Se excluye el génesis (índice 0): su timestamp no es un intervalo de minado
        times = [b["header"]["timestamp"] for b in islice(chain, 1, None) if "header" in b]
        if len(times) < 2:
            return 0.0
        intervals = (actual - anterior for anterior, actual in pairwise(times))
        return round(sum(intervals) / (len(times) - 1), 3)

    def _compute_tps(self, chain: List[dict]) -> float:
        if len(chain) < 2:
            return 0.0
        first_ts = chain[1]["header"]["timestamp"]
        last_ts = chain[-1]["header"]["timestamp"]
        elapsed = last_ts - first_ts
        if elapsed <= 0:
            return 0.0
        total_tx = sum(len(b.get("transactions", [])) for b in islice(chain, 1, None))
        return round(total_tx / elapsed, 6)

    def _daily_counts(self, chain: List[dict]) -> Dict[str, int]:
        daily: Dict[date, int] = defaultdict(int)
        for block in chain:
            ts = block.get("header", {}).get("timestamp", 0)
            day = datetime.fromtimestamp(ts).date()
            daily[day] += len(block.get("transactions", []))
        return dict(sorted((day.strftime("%Y-%m-%d"), count) for day, count in daily.items()))

    def _summarize_transactions(self, report: ChainReport, chain: List[dict],
                                issuers: Dict[str, str], local_verifications: Optional[int]) -> None:
        tx_types: Counter = Counter()
        senders: Counter = Counter()
        institutions: Counter = Counter()
        programs: Counter = Counter()
        issued = revoked = 0

        for block in chain:
            for tx in block.get("transactions", []):
                tx_type = tx.get("type", "UNKNOWN")
                tx_types[tx_type] += 1
                sender = tx.get("sender", "")
                if sender:
                    senders[sender] += 1
                if tx_type == "CREDENTIAL_ISSUE":
                    issued += 1
                    payload = tx.get("payload", {})
                    # La institución no viaja en la TX: sale del registro de emisores.
                    institutions[issuers.get(sender, "N/A")] += 1
                    programs[payload.get("program", "N/A")] += 1
                elif tx_type == "CREDENTIAL_REVOKE":
                    revoked += 1

        total = sum(tx_types.values()) or 1
        report.tx_type_distribution = {
            tx_type: {"count": count, "pct": round(count / total * 100, 2)}
            for tx_type, count in tx_types.most_common()
        }
        report.top_senders = senders.most_common(10)
        report.credential_stats = {
            "issued": issued,
            "revoked": revoked,
            "active": issued - revoked,
            "top_institutions": dict(institutions.most_common(5)),
            "top_programs": dict(programs.most_common(5)),
        }
        if local_verifications is not None:
            # Verificar es una lectura (GET), no una TX: esta cifra es solo de este nodo.
            report.credential_stats["local_verifications"] = local_verifications

    def _health_score(self, report: ChainReport) -> float:
        score = 1.0
        if report.avg_block_time_s > 60:
            score -= 0.2
        if report.throughput_tps < 0.001 and report.total_transactions > 0:
            score -= 0.1
        cred = report.credential_stats
        if cred.get("issued", 0) > 0:
            revoke_rate = cred.get("revoked", 0) / cred["issued"]
            if revoke_rate > 0.1:
                score -= 0.2
        return round(max(0.0, min(1.0, score)), 3)

    def _generate_recommendations(self, report: ChainReport) -> List[str]:
        recs = []
        if report.avg_block_time_s > 30:
            recs.append("El tiempo de bloque es elevado; considerar reducir dificultad o usar PBFT")
        if report.throughput_tps < 0.01:
            recs.append("TPS bajo; evaluar ajuste de tamaño de bloque o lote de transacciones")
        if report.network_health_score < 0.7:
            recs.append("Puntuación de salud baja; revisar estado de nodos y conectividad")
        if not recs:
            recs.append("Red operando dentro de parámetros óptimos")
        return recs
