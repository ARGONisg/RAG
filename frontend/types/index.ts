export type Citation = {
  source_file: string;
  page_number: number;
  score?: number;
  excerpt?: string;
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
};

export type ChatSession = {
  id: string;
  title: string;
  messages: Message[];
  currentDoc: string | null;
  createdAt: number;
};

export type DocumentProcessingJob = {
  jobId: string;
  filename: string;
  status: "queued" | "checking_ocr" | "running_ocr" | "indexing" | "completed" | "failed";
  message: string;
  currentPage: number;
  totalPages: number;
  progressPercent: number;
  chunksIndexed: number;
  ocrUsed: boolean;
  error?: string | null;
};
