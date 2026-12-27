import type { Metadata } from "next";
import { LegalPage } from "../legal";
import { pageMeta } from "../seo";

export const metadata: Metadata = pageMeta({ title: "Privacidade · Kortes", description: "Quais dados o Kortes e o site usam, para quê, por quanto tempo e como pedir para apagar.", path: "/privacidade" });

const SECTIONS = [
  { h: "Seus vídeos ficam no seu computador", p: [
    "O Kortes baixa, processa e guarda os vídeos e os cortes no seu próprio computador. Eles não são enviados para os nossos servidores: para transcrever, pode ir só o áudio, como explicado abaixo.",
  ] },
  { h: "O que vai para a inteligência artificial", p: [
    "Para escolher e revisar os cortes, o texto do que é falado no vídeo (a transcrição) é enviado ao nosso servidor de inteligência artificial e aos provedores de IA que ele usa.",
    "Para transcrever, o áudio do vídeo ou da live passa pelo nosso servidor, que o entrega a um serviço de transcrição, a AssemblyAI ou a Groq, sob a política de privacidade de cada um. Eles podem usar o áudio para melhorar os próprios serviços, conforme essas políticas. O nosso servidor não guarda o áudio nem o texto: só quanto tempo de áudio foi transcrito, para controlar o uso, e o motivo quando algo falha. Depois que o seu computador recebe o texto, pedimos à AssemblyAI que apague a cópia dela.",
    "Se preferir que o áudio não saia do seu computador, escolha isso em Configurações, Transcrição. Se você conectar a sua própria chave da AssemblyAI, o áudio vai direto do seu computador para ela.",
  ] },
  { h: "Dados que guardamos", p: [
    "Conta: e-mail, nome (se você informar), senha protegida (não conseguimos ler a sua senha), plano e data de validade.",
    "Uso: um código que identifica o seu computador, a versão do programa, a data do último uso e, para cada vídeo ou live cortado, o título, o link ou um código dele e quantos cortes saíram. Quando um vídeo falha, também o motivo do erro, a etapa e a quantidade de memória do computador. Isso serve para contar os cortes do plano, corrigir problemas, dar suporte e evitar abuso.",
    "Suporte: as mensagens que você nos envia e o contato que você informar.",
    "Pagamento: a Kirvano processa a compra e nos informa seus dados de comprador e o plano. Não recebemos o número do seu cartão.",
    "Segurança: o endereço de internet (IP) é guardado por pouco tempo para limitar tentativas de login e abusos do site.",
  ] },
  { h: "Quando você visita o site", p: [
    "Para entender o que funciona no site, guardamos os passos da visita: de onde você veio, as partes que viu, se clicou em baixar ou no pagamento, o tipo de aparelho e o estado. Isso fica ligado a um código aleatório salvo no seu navegador, sem nome, e-mail ou endereço de internet (IP), e é apagado depois de 6 meses sem visita. Se você comprar, a compra pode ser ligada a essa visita para sabermos o que trouxe você.",
    "Também usamos a medição de visitas e de velocidade da Vercel, que hospeda o site.",
    "Cookies de anúncios (Meta e TikTok) só são usados se você aceitar quando o site perguntar. Para mudar de ideia ou apagar o código da visita, limpe os dados deste site no seu navegador.",
  ] },
  { h: "Com quem os dados são compartilhados", p: [
    "Apenas com os serviços necessários para o Kortes funcionar: hospedagem e medição do site, banco de dados, envio de e-mails, pagamento, transcrição e inteligência artificial. Não vendemos seus dados.",
  ] },
  { h: "Seus direitos", p: [
    "Pela Lei Geral de Proteção de Dados (LGPD), você pode pedir para ver, corrigir ou apagar os seus dados. Peça pelo botão de mensagens do Kortes. Podemos precisar manter registros de pagamento pelo prazo que a lei exige.",
  ] },
  { h: "Mudanças", p: [
    "Se esta política mudar de forma importante, avisamos em Novidades, dentro do programa.",
  ] },
];

export default function PrivacyPage() {
  return <LegalPage title="Privacidade" updated="27 de dezembro de 2026" sections={SECTIONS} />;
}
