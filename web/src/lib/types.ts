// Shapes of the JSON written by pipeline/src/capital_radar/export.py.

export type Category = "sovereign_wealth" | "public_pension" | "endowment" | "foundation";
export type Status = "new" | "increased" | "decreased" | "exited" | "unchanged";
export type CategoryMix = Record<Category, number>;

export interface Meta {
  data_version: number;
  generated_at: string;
  /** The default quarter: the newest whose 13F deadline has passed. */
  latest_quarter: string | null;
  /** Ended, but filings are still arriving; null outside those 45 days. */
  in_progress_quarter?: string | null;
  quarters: string[];
  institutions_tracked: number;
  institutions: { cik: number; label: string; category: Category }[];
}

/** One scheduled pipeline run, from the bucket's current.json. */
export interface PipelineRun {
  started_at: string;
  finished_at?: string;
  mode: "daily" | "intraday";
  status: "ok" | "failed";
  new_filings?: number;
  published?: string | null;
  error?: string;
}

export interface PipelineStatus {
  release: string;
  generated_at: string;
  checked_at: string | null;
  runs: PipelineRun[];
}

export interface Headline {
  quarter: string;
  institutions_filed: number;
  institutions_compared: number;
  new_positions: number;
  exits: number;
  buys: number;
  sells: number;
  net_flow_usd: number;
  total_value_usd: number;
}

export interface SectorFlow {
  sector: string;
  buy_flow_usd: number;
  sell_flow_usd: number;
  net_flow_usd: number;
}

export interface Overview {
  quarter: string;
  period: string;
  institutions_tracked: number;
  headline: Headline;
  history: Headline[];
  filings_by_week: { week_start: string; filings: number }[];
  net_flow_by_sector: SectorFlow[];
}

export interface SecurityRef {
  key: string;
  ticker: string | null;
  cusip: string;
  name: string;
  sector: string;
}

export interface StockRollup extends SecurityRef {
  buyers: number;
  new_positions: number;
  sellers: number;
  exits: number;
  holders: number;
  split_adjusted: number;
  corporate_actions: number;
  buyer_mix: CategoryMix;
  exit_mix: CategoryMix;
  net_flow_usd: number;
}

export interface RankedStocks {
  quarter: string;
  stocks: StockRollup[];
}

export interface Filing {
  accession: string;
  cik: number;
  institution: string | null;
  category: Category | null;
  form: string;
  period: string;
  quarter: string;
  filed_date: string;
  amendment_type: string | null;
  report_type: string | null;
  url: string;
  table_entry_total: number | null;
  table_value_total: number | null;
  row_count: number;
  rows_value_usd: number;
  table_missing: boolean;
}

export interface FilingsFeed {
  quarter: string;
  filings: Filing[];
}

export interface Summary {
  text: string;
  model: string;
  created_at: string;
}

export interface Summaries {
  quarter: string;
  author: string;
  quarter_summary: Summary | null;
  institutions: Record<string, Summary>;
}

export interface InstitutionHeadline {
  positions: number;
  total_value_usd: number;
  new: number;
  increased: number;
  decreased: number;
  exited: number;
  unchanged: number;
  split_adjusted: number;
  corporate_actions: number;
  net_flow_usd: number;
}

export interface Change extends SecurityRef {
  share_type: string;
  put_call: string | null;
  status: Status;
  split_adjusted: boolean;
  corporate_action: string | null;
  prev_cusip: string | null;
  prev_shares: number;
  curr_shares: number;
  prev_value_usd: number;
  curr_value_usd: number;
  pct_change: number | null;
  est_flow_usd: number | null;
}

export interface SectorWeight {
  sector: string;
  prev_weight: number;
  curr_weight: number;
  change: number;
}

export interface Institution {
  cik: number;
  label: string;
  category: Category;
  edgar_name: string | null;
  quarter: string;
  filed: boolean;
  disclosed: boolean;
  table_missing: boolean;
  compared: boolean;
  headline: InstitutionHeadline;
  changes: Change[];
  sector_weights: SectorWeight[];
  filings: Filing[];
}

export interface InstitutionsIndex {
  quarter: string;
  institutions: {
    cik: number;
    label: string;
    category: Category;
    disclosed: boolean;
    compared: boolean;
    table_missing: boolean;
    last_filed_date: string | null;
    headline: InstitutionHeadline;
  }[];
}

export interface Holder {
  cik: number;
  institution: string;
  category: Category;
  status: Status;
  split_adjusted: boolean;
  corporate_action: string | null;
  prev_shares: number;
  curr_shares: number;
  curr_value_usd: number;
  pct_change: number | null;
  est_flow_usd: number | null;
}

export interface StockTotals {
  holders: number;
  buyers: number;
  sellers: number;
  net_flow_usd: number;
  total_value_usd: number;
}

export interface Stock extends SecurityRef {
  quarter: string;
  holders: Holder[];
  totals: StockTotals;
}

export interface StocksIndex {
  quarter: string;
  stocks: (SecurityRef & StockTotals)[];
}
