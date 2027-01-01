/** Хто відповідає, коли агента не названо (AH-345): wanted — вибір людини («» — вибирає Mozok), now — хто це зараз. */
export interface AgentChoiceInfo { wanted: string; now: string; installed: string[] }
/** Хто може виконувати доручення; agent — кого пропонувати новому. */
export interface ErrandAgents {
  agents?: { id: string; models: { id: string; title: string; efforts?: string[] }[]; efforts: string[] }[]; agent?: string;
}
