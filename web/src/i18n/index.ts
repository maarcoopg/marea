import {useIdioma} from '../lib/ruta';
import type {Idioma} from './idioma';
import {es, type Textos} from './es';
import {en} from './en';

const TEXTOS: Record<Idioma, Textos> = {es, en};

/** Textos del idioma de la URL. */
export const useT = () => TEXTOS[useIdioma()];
