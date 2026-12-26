// Ready-made messages for the panel (Clientes and Nova mensagem). The owner picks one, edits it
// and sends it. The first line becomes the conversation's title in the app.

import type { StageKey } from "./flow";

export type Template = {
  key: string;
  label: string;
  about: string;
  body: string;
  /** Free cuts that go with the message (only to one customer, whose PC is known). */
  gift?: number;
};

const EVERYONE: StageKey[] = ["first_login", "no_cut", "free", "exhausted", "pro", "expired"];

const TEMPLATES: (Template & { stages: StageKey[] })[] = [
  {
    key: "ouvir", stages: ["exhausted"], label: "Pedir opinião", about: "Só ouvir, sem falar de plano.",
    body: `Oi{nome}! O que você achou dos seus cortes?

Aqui é da equipe do Kortes. Vi que você usou os cortes grátis e queria muito saber a sua opinião: o que ficou bom e o que você mudaria?

Pode responder por aqui mesmo, com sinceridade. Isso ajuda bastante a melhorar o app.`,
  },
  {
    key: "ajudar", stages: ["exhausted", "free"], label: "Oferecer ajuda", about: "Para quem talvez não tenha gostado do resultado.",
    body: `Oi{nome}! Os cortes ficaram do jeito que você queria?

Às vezes um ajuste simples muda bastante o resultado: a duração dos cortes, a posição da webcam ou o estilo da legenda.

Se algo não ficou legal, me conta que tipo de vídeo você corta e eu te ajudo a acertar.`,
  },
  {
    key: "corrigido", stages: ["free"], label: "Vídeo que falhou", about: "Mande depois que a correção sair. Confira o que falhou em Uso do app.",
    body: `Oi{nome}! Desculpa pelo vídeo que não virou corte

Vi que você tentou cortar um vídeo longo e ele falhou. Melhoramos essa parte: agora o Kortes usa bem menos memória e mostra quanto tempo falta.

Para receber a correção, feche e abra o Kortes de novo e aceite a atualização. Os cortes grátis que não saíram continuam com você.

Se falhar de novo, é só responder aqui que eu resolvo com você.`,
  },
  {
    key: "presente", stages: ["exhausted"], gift: 5, label: "Dar 5 cortes", about: "Um presente, sem compromisso.",
    body: `Oi{nome}! Liberei mais 5 cortes grátis para você

Vi que os seus acabaram e quis te dar mais um tempo para testar com calma. Eles já estão liberados neste PC: é só abrir o Kortes e cortar.

Se puder, depois me conta o que achou. Sem compromisso nenhum.`,
  },
  {
    key: "convite", stages: ["exhausted"], label: "Convite leve", about: "Fala do Pro, sem pressão.",
    body: `Oi{nome}! Que bom que você testou o Kortes

Você usou todos os cortes grátis, e espero que algum deles já tenha rendido um bom post.

Se quiser continuar, o plano Pro tira o limite e a marca d'água. Fica em Configurações, sem pressa. E se ainda não for a hora, tudo bem: me conta o que faltou para o Kortes te ajudar mais.`,
  },
  {
    key: "comecar", stages: ["no_cut"], label: "Ajudar a começar", about: "Entrou e ainda não cortou nada.",
    body: `Oi{nome}! Precisa de uma mão para fazer o primeiro corte?

É só colar na tela inicial o link de um vídeo do YouTube ou de uma live que esteja no ar. O Kortes escolhe os melhores momentos e entrega os cortes prontos.

Se travou em alguma parte, me conta por aqui que eu te ajudo.`,
  },
  {
    key: "assinante", stages: ["pro"], label: "Agradecer", about: "Cuidar de quem já paga.",
    body: `Oi{nome}! Que bom ter você no Kortes Pro

Queria saber como está sendo no dia a dia. Tem alguma coisa que te atrapalha ou que você gostaria que o Kortes fizesse?

Pode mandar por aqui, eu respondo.`,
  },
  {
    key: "voltar", stages: ["expired"], label: "Entender a saída", about: "Perguntar antes de convidar de volta.",
    body: `Oi{nome}! Como foi a sua experiência com o Kortes?

Vi que o seu plano Pro venceu, e está tudo bem. Só queria entender: faltou alguma coisa, ou não era o momento?

Se quiser voltar, a opção de assinar fica em Configurações. E se eu puder ajudar em algo, é só responder aqui.`,
  },
  {
    key: "sugestao", stages: EVERYONE, label: "Pedir sugestão", about: "Serve para qualquer pessoa.",
    body: `Oi{nome}! O que você gostaria de ver no Kortes?

Estou escolhendo as próximas melhorias do app e a sua ideia conta muito. Pode ser algo novo ou algo que te incomoda hoje.

É só responder por aqui.`,
  },
];

/** The messages that fit everyone in these stages, with the person's first name when there is one. */
export function templatesFor(stages: readonly StageKey[], options: { name?: string; gifts?: boolean } = {}): Template[] {
  const first = (options.name ?? "").trim().split(/\s+/)[0];
  return TEMPLATES
    .filter((t) => stages.every((stage) => t.stages.includes(stage)) && (!t.gift || options.gifts))
    .map(({ key, label, about, gift, body }) => ({ key, label, about, gift, body: body.replace("{nome}", () => (first ? `, ${first}` : "")) }));
}
