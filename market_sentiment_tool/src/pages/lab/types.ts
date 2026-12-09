/** /api/lab/stocks (tradehub/api/routers/lab.py, built by tradehub/scripts/stock_lab_run.py). Percentages only. */
export type RangeStatus = "on_track" | "lagging" | "broken" | "pending" | "waiting";
export interface ConePoint { k: number; p5: number; p50: number; p95: number }
export interface DailyRow { day: string; ret: number; bench: number; spy: number | null; qqq: number | null }
export interface BoardRow {
  id: string; idea_id: number; label: string; kind: "hold" | "timed" | "option"; book: string[];
  days: number; return_pct: number | null; vs_bench: number | null; vs_spy: number | null; vs_qqq: number | null;
  status: RangeStatus; under_days: number; cone: ConePoint[]; live: number[]; hindsight: boolean;
  claim: { holds: boolean | null; label: string; days?: number } | null;
  critic: Record<string, { recommendation: string; reasons?: string[] }> | null;
  since: string | null; as_of: string | null; spec: string | null; daily?: DailyRow[];
  /** The job could not read this idea tonight (status is then "pending"). */
  error?: string;
}
export interface LabTrial { id: string; name: string; n: number | null; needed: number; unit: string; status: string;
                            score: number | null; score_label: string | null; note?: string | null; source: string;
                            /** Muse trials: past 2 weekdays since its last push. */ stale?: boolean }
export interface LabBoard {
  /** as_of: when the job ran; data_as_of: the newest shadow day on the board, which dates it. */
  as_of: string; data_as_of?: string | null; stale: boolean;
  counts: { on_track: number; lagging: number; broken: number; trials_recording: number;
            filing_n: number | null; filing_needed: number | null };
  board: BoardRow[]; trials: LabTrial[]; filings: FilingRow[];
  graveyard: { id: string; label: string | null; why: string; at: string | null }[];
}

/** Filing reads (plan task 9): the classifications grade, plus the debates and guidance trials as served. */
export interface ClassificationGrade { id: "classifications"; name: string; source: string; n_graded: number; needed: number;
  spread_20: number | null; spread_60: number | null; vs_qqq_20: number | null; band: [number, number] | null;
  verdict: string; pass_bar: number; unit: string }
export type FilingRow = ClassificationGrade | (LabTrial & { id: string });
