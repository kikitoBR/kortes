import type { Metadata } from "next";
import { LegalPage } from "../legal";
import { pageMeta } from "../seo";

export const metadata: Metadata = pageMeta({ title: "Termos de uso · Kortes", description: "As regras para usar o Kortes: conta, planos, pagamento, cancelamento e uso dos cortes.", path: "/termos" });

const SECTIONS = [
  { h: "O que é o Kortes", p: [
    "O Kortes é um programa para Windows que usa inteligência artificial para encontrar momentos em vídeos e lives e montar cortes verticais. Ao criar uma conta, instalar ou assinar o Kortes, você concorda com estes termos.",
  ] },
  { h: "Sua conta", p: [
    "Você entra com o seu e-mail e uma senha. Cuide da senha: o que for feito na sua conta é de sua responsabilidade.",
    "Cada conta funciona em um computador por vez. Para trocar de computador, fale com o suporte pelo botão de mensagens do programa.",
  ] },
  { h: "Plano grátis", p: [
    "O plano grátis dá uma quantidade limitada de cortes por computador, com a marca d'água do Kortes. A quantidade em vigor aparece na página de planos e dentro do programa.",
  ] },
  { h: "Assinatura e pagamento", p: [
    "O Kortes Pro é vendido em assinatura mensal ou anual, pelo preço mostrado na página de planos no momento da compra. O pagamento é processado pela Kirvano.",
    "A assinatura renova sozinha até você cancelar. Ao cancelar, o Pro continua até o fim do período já pago.",
    "Compras feitas pela internet podem ser desistidas em até 7 dias, com devolução do valor, conforme o Código de Defesa do Consumidor. Depois do reembolso, a conta volta ao plano grátis.",
  ] },
  { h: "Os vídeos que você corta", p: [
    "Use apenas vídeos e lives que são seus ou que você tem autorização para usar. Você é responsável pelo conteúdo que corta e publica, e por respeitar os direitos de quem o criou e as regras de cada plataforma.",
    "Os cortes que você faz são seus: o Kortes não pede nenhum direito sobre eles.",
  ] },
  { h: "O que não é permitido", p: [
    "Não é permitido usar o Kortes para atividades ilegais, tentar burlar os limites dos planos, compartilhar a conta ou revender o acesso. Contas que fizerem isso podem ser bloqueadas.",
  ] },
  { h: "Limites do serviço", p: [
    "A inteligência artificial pode errar: confira cada corte, título e legenda antes de publicar. O Kortes não garante visualizações, viralização ou monetização.",
    "O programa depende da internet, das plataformas de vídeo e de servidores que podem ficar fora do ar por algum tempo.",
  ] },
  { h: "Mudanças e contato", p: [
    "Estes termos podem mudar. Mudanças importantes são avisadas em Novidades, dentro do programa. Dúvidas? Use o botão de mensagens do Kortes.",
  ] },
];

export default function TermsPage() {
  return <LegalPage title="Termos de uso" updated="21 de dezembro de 2026" sections={SECTIONS} />;
}
