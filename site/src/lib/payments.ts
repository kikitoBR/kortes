// Kirvano's events, in words, and which of them are a checkout that stopped before paying.
export const EVENT_LABELS: Record<string, string> = {
  SALE_APPROVED: "Compra aprovada",
  SUBSCRIPTION_RENEWED: "Assinatura renovada",
  SUBSCRIPTION_PLAN_CHANGED: "Plano trocado",
  SUBSCRIPTION_CANCELED: "Assinatura cancelada",
  SUBSCRIPTION_EXPIRED: "Assinatura vencida",
  SALE_REFUNDED: "Reembolso",
  SALE_CHARGEBACK: "Chargeback",
  SALE_MED: "Devolução do Pix",
  SALE_REFUSED: "Compra recusada",
  PIX_GENERATED: "Pix gerado",
  PIX_EXPIRED: "Pix vencido",
  BANK_SLIP_GENERATED: "Boleto gerado",
  BANK_SLIP_EXPIRED: "Boleto vencido",
  ABANDONED_CART: "Carrinho abandonado",
};
export const UNPAID_EVENTS = ["SALE_REFUSED", "PIX_GENERATED", "PIX_EXPIRED", "BANK_SLIP_GENERATED", "BANK_SLIP_EXPIRED", "ABANDONED_CART"];
export const eventLabel = (event: string) => EVENT_LABELS[event] ?? (event || "—");
