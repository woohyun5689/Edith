import { invoke, isTauri } from '@tauri-apps/api/core';

export type PetActivity = 'idle' | 'listening' | 'processing' | 'speaking';

export type PetSnapshot = {
  activity: PetActivity;
  visible: boolean;
  revision: number;
};

export const PET_ACTIVITY_EVENT = 'desktop-pet-activity';
export const PET_OPEN_CHAT_EVENT = 'desktop-pet-open-chat';
export const PET_CAPTION_EVENT = 'desktop-pet-caption';

export type PetVoiceTurn = {
  id: string;
  question: string;
  answer: string;
  pending: boolean;
};

export type PetCaptionSnapshot = {
  turn: PetVoiceTurn | null;
  revision: number;
};

export type PetVoiceCaption = {
  progress: (answer: string) => void;
  finish: (answer: string) => void;
};

let latestCaption = '';
let captionDelivery = Promise.resolve();

export function startPetVoiceCaption(question: string): PetVoiceCaption | undefined {
  question = question.trim();
  if (!isTauri() || !question) return;
  const id = crypto.randomUUID();
  latestCaption = id;
  const publish = (answer: string, pending: boolean) => {
    if (latestCaption !== id) return;
    const turn: PetVoiceTurn = { id, question, answer, pending };
    captionDelivery = captionDelivery.then(async () => {
      if (latestCaption === id) await invoke('set_desktop_pet_voice_turn', { turn });
    }).catch(console.warn);
  };
  publish('', true);
  return {
    progress: answer => publish(answer, true),
    finish: answer => publish(answer, false),
  };
}

type ActivitySignals = {
  speaking: boolean;
  listening: boolean;
  processing: boolean;
};

export function petActivity({ speaking, listening, processing }: ActivitySignals): PetActivity {
  if (speaking) return 'speaking';
  if (listening) return 'listening';
  if (processing) return 'processing';
  return 'idle';
}
