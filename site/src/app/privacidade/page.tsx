import type { Metadata } from "next";
import { LegalPage } from "../legal";

export const metadata: Metadata = { title: "Privacidade · Kortes", description: "Quais dados o Kortes usa e para quê." };

const SECTIONS = [
  { h: "Seus vídeos ficam no seu computador", p: [
    "O Kortes baixa, processa e guarda os vídeos e os cortes no seu próprio computador. Eles não são enviados para os nossos servidores.",
  ] },
  { h: "O que vai para a inteligência artificial", p: [
    "Para escolher e revisar os cortes, o texto do que é falado no vídeo (a transcrição) é enviado ao nosso servidor de inteligência artificial e aos provedores de IA que ele usa.",
    "A transcrição é feita no seu computador ou, se você conectar uma chave da AssemblyAI, por ela: nesse caso o áudio é enviado à AssemblyAI, sob a política de privacidade dela.",
  ] },
  { h: "Dados que guardamos", p: [
    "Conta: e-mail, nome (se você informar), senha protegida (não conseguimos ler a sua senha), plano e data de validade.",
    "Uso: um código que identifica o seu computador, a versão do programa, a data do último uso e, para cada vídeo ou live cortado, o título, o link ou um código dele e quantos cortes saíram. Isso serve para contar os cortes do plano, dar suporte e evitar abuso.",
    "Suporte: as mensagens que você nos envia e o contato que você informar.",
    "Pagamento: a Kirvano processa a compra e nos informa seus dados de comprador e o plano. Não recebemos o número do seu cartão.",
    "Segurança: o endereço de internet (IP) é guardado por pouco tempo para limitar tentativas de login.",
  ] },
  { h: "Com quem os dados são compartilhados", p: [
    "Apenas com os serviços necessários para o Kortes funcionar: hospedagem do site e do banco de dados, envio de e-mails, pagamento e inteligência artificial. Não vendemos seus dados.",
  ] },
  { h: "Seus direitos", p: [
    "Pela Lei Geral de Proteção de Dados (LGPD), você pode pedir para ver, corrigir ou apagar os seus dados. Peça pelo botão de mensagens do Kortes. Podemos precisar manter registros de pagamento pelo prazo que a lei exige.",
  ] },
  { h: "Mudanças", p: [
    "Se esta política mudar de forma importante, avisamos em Novidades, dentro do programa.",
  ] },
];

export default function PrivacyPage() {
  return <LegalPage title="Privacidade" updated="21 de dezembro de 2026" sections={SECTIONS} />;
}
