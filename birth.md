I would like to build a vocabulary app for Spanish-English and English-German. 
It should be a quite smart app: 
- I can add new words / term(s) with its translation  (via a dedicated button). It should then be stored in a DB (with the date when it was added).
- There should be functionalility that allows me (when triggered on demand) to call an LLM and add 2 example sentences (using the word) for each word in DB. When trigger it would only include in the prompt and answer those words that don't have an example sentence in the DB yet. 
- When being quizzed on words we should randomly alternate the direction in which I need to translate. I myself will say if I remember it correctly or not. The explanstions (if available) should be shown in the solution (smaller font size). 

- In the DB (or some simple local storage) we should also keep track of how often the term was asked, how often it was correctly / incorrectly answered.  When quizzing, then I should be quizzed more often on the terms that I got wrong in the past (e.g., in the beginning the term has a random chance and the more often I am rightly (wrongly) getting it the less (more) often it should appear again). 

- Let's also show statistics on how many words (per language) I have been quized (in the last week)

