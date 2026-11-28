export const ALLOWED_IMAGE_MIME_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
])

export const MAX_IMAGE_BYTES = 10 * 1024 * 1024

export interface FileValidationResult {
  valid: boolean
  error?: string
}

export function validateCircuitImageFile(
  file: Pick<File, 'type' | 'size' | 'name'>,
  maxBytes: number = MAX_IMAGE_BYTES
): FileValidationResult {
  if (!ALLOWED_IMAGE_MIME_TYPES.has(file.type)) {
    return {
      valid: false,
      error:
        'Unsupported image format. Please upload a PNG, JPEG, or WEBP photograph.',
    }
  }
  if (file.size <= 0) {
    return {
      valid: false,
      error: 'Selected image file is empty.',
    }
  }
  if (file.size > maxBytes) {
    return {
      valid: false,
      error: `Image exceeds the ${(maxBytes / (1024 * 1024)).toFixed(0)} MB upload limit.`,
    }
  }
  return { valid: true }
}
