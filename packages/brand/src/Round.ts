/** Round a coordinate to a tenth, which keeps the drawings short. */
export const round = (value: number): string => String(Math.round(value * 10) / 10);
