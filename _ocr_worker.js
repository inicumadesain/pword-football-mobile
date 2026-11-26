const { createWorker } = require('tesseract.js');

const imagePath = process.argv[2];
if (!imagePath) {
  console.error(JSON.stringify({ error: 'No image path provided' }));
  process.exit(1);
}

(async () => {
  const worker = await createWorker('eng');
  try {
    await worker.setParameters({
      tessedit_pageseg_mode: '6',
    });
    const res = await worker.recognize(imagePath, {}, { tsv: true, text: true });
    const words = [];
    if (res.data && res.data.tsv) {
      const lines = res.data.tsv.split('\n');
      for (const l of lines) {
        if (!l.startsWith('5\t')) continue;
        const cols = l.split('\t');
        const txt = (cols[11] || '').trim();
        if (!txt) continue;
        words.push({
          x: parseInt(cols[6], 10) || 0,
          y: parseInt(cols[7], 10) || 0,
          w: parseInt(cols[8], 10) || 0,
          h: parseInt(cols[9], 10) || 0,
          conf: parseFloat(cols[10]) || 0,
          text: txt
        });
      }
    }
    console.log(JSON.stringify({
      text: (res.data && res.data.text) || '',
      confidence: (res.data && res.data.confidence) || 0,
      words
    }));
  } catch (err) {
    console.error(JSON.stringify({ error: err.message }));
    process.exit(1);
  } finally {
    await worker.terminate();
  }
})();
